"""Vehicle kernels: perception of the surroundings, car following, lane changes and insertion.

Every kernel reads the state at time t and only writes the vehicle it owns, so the result does not
depend on the execution order.
"""

import warp as wp

from ..network.compiled import CELL
from .types import (
    FAR,
    GREEN,
    M_ARRIVED,
    M_CROSSED,
    M_CROSSED_FAST,
    M_DELAY,
    M_DISTANCE,
    M_DROPPED,
    M_ELECTRICITY,
    M_ENTERED,
    M_FULL,
    M_MISSED,
    M_OUTSIDE,
    M_PETROL,
    M_STOPS,
    M_TRAVEL,
    M_WAIT,
    NOBODY,
    PACK,
    R_ARRIVAL,
    R_BLOCK,
    R_DRIVER,
    R_LAPSE,
    R_NOISE,
    R_ROUTE,
    RED,
    STOPPED,
    TOLERANCE,
    WAIT_BIN,
    WAIT_BINS,
    YELLOW,
    City,
    Net,
    Params,
    Scratch,
    Signals,
    Source,
    Vehicles,
    stream,
)

LOOK = 26  # cells scanned ahead, about 100 m
BORED = 5.0  # s, a stop shorter than this keeps the driver attentive
ENTRY_ROOM = 15.0  # m, kept free of lane changes so that insertion is always safe
CROSSWALK = 6.0  # m, from the stop line of a crosswalk to the end of the movement


@wp.func
def pack(position: float, slot: int) -> int:
    """Sortable integer: decimetres first, slot second."""
    return int((position + 50.0) * 10.0) * PACK + slot


@wp.func
def packed_position(packed: int) -> float:
    return float(packed / PACK) / 10.0 - 50.0


@wp.func
def positive(state: wp.uint32, mean: float, cv: float) -> float:
    """Normal draw kept within two deviations, so always positive for cv < 0.5."""
    return mean * (1.0 + cv * wp.clamp(wp.randn(state), -2.0, 2.0))


@wp.func
def movement_to(net: Net, lane: int, edge: int) -> int:
    for m in range(net.lane_m0[lane], net.lane_m0[lane] + net.lane_nm[lane]):
        if net.el_edge[net.el_to[m]] == edge:
            return m
    return -1


@wp.func
def pick_edge(net: Net, src: Source, city: City, e: int, edge: int, uid: int, dest: int, hops: int) -> int:
    """Following edge of a vehicle on ``edge``, or -1 when it leaves the network here."""
    a = net.edge_n0[edge]
    b = net.edge_n0[edge + 1]
    if a == b:
        return -1
    if dest >= 0:
        hop = src.hop[e, dest, edge]
        if hop >= 0:
            return hop
    total = float(0.0)
    for k in range(a, b):
        if city.closed[e, net.next_edge[k]] == 0:
            total += src.share[k]
    if total <= 0.0:
        return net.next_edge[a]
    u = wp.randf(stream(city.seed[e], uid, R_ROUTE, hops)) * total
    last = int(-1)
    for k in range(a, b):
        if city.closed[e, net.next_edge[k]] == 0 and src.share[k] > 0.0:
            last = net.next_edge[k]
            u -= src.share[k]
            if u < 0.0:
                return last
    return last


@wp.kernel
def highest_slot(v: Vehicles, highest: wp.array(dtype=wp.int32)):
    """One more than the last slot in use, over all cities."""
    e, i = wp.tid()
    if v.el[e, i] >= 0:
        wp.atomic_max(highest, 0, i + 1)


@wp.kernel
def clear_elements(s: Scratch):
    e, i = wp.tid()
    s.occupied[e, i] = 0
    s.arrival[e, i] = FAR
    s.courteous[e, i] = 0
    s.tail[e, i] = NOBODY
    s.overhang[e, i] = NOBODY
    s.inbound[e, i] = 0


@wp.kernel
def locate(net: Net, v: Vehicles, s: Scratch):
    """Writes every vehicle in the cell of its front bumper."""
    e, i = wp.tid()
    el = v.el[e, i]
    if el >= 0:
        wp.atomic_max(s.cell, e, net.el_cell0[el] + int(v.pos[e, i] / CELL), i)


@wp.func
def braking(speed: float, distance: float) -> float:
    """Deceleration needed to stop within ``distance``."""
    return speed * speed / (2.0 * wp.max(0.1, distance))


@wp.func
def committed(prm: Params, speed: float, distance: float) -> bool:
    """Too fast and too close to stop at the line. The last metre is within a driver's reach."""
    return braking(speed, distance + 1.0) >= prm.hard_braking


@wp.func
def stops_at_light(net: Net, prm: Params, sig: Signals, v: Vehicles, e: int, i: int, m: int, left: float) -> bool:
    g = net.el_group[m]
    if g < 0:
        return False
    j = net.el_junction[m]
    light = sig.light[e, j, g]
    if left < 4.0 and v.wait[e, i] > 2.0 and yields(net, m):
        # A vehicle that waited for a gap clears the junction once oncoming traffic has stopped.
        if light == YELLOW or (light == RED and float(sig.age[e, j, g]) * prm.dt < prm.late_clearing):
            return False
    if light == YELLOW:
        return braking(v.speed[e, i], left) <= v.yellow_decel[e, i]
    return light == RED


@wp.func
def still_reacting(net: Net, prm: Params, sig: Signals, v: Vehicles, e: int, i: int, m: int) -> bool:
    """The light has just turned green and the first driver has not started yet."""
    g = net.el_group[m]
    if g < 0 or v.speed[e, i] >= STOPPED or v.wait[e, i] <= 2.0:
        return False
    j = net.el_junction[m]
    return sig.light[e, j, g] == GREEN and float(sig.age[e, j, g]) * prm.dt < v.reaction[e, i]


@wp.kernel
def perceive(net: Net, sig: Signals, prm: Params, v: Vehicles, s: Scratch):
    """Aggregates what a driver needs to know about lanes and movements."""
    e, i = wp.tid()
    el = v.el[e, i]
    if el < 0:
        return
    rear = v.pos[e, i] - v.length[e, i]
    if el >= net.n_lanes:
        wp.atomic_add(s.occupied, e, el, 1)
        wp.atomic_add(s.inbound, e, net.el_to[el], int(10.0 * (v.length[e, i] + prm.min_gap)))
        if rear < 1.0:
            wp.atomic_min(s.overhang, e, net.el_from[el], pack(rear, i))
        return
    wp.atomic_min(s.tail, e, el, pack(rear, i))
    if rear < -prm.exit_margin and v.last_move[e, i] >= 0:
        wp.atomic_add(s.occupied, e, v.last_move[e, i], 1)
    m = v.plan[e, i]
    if m < 0:
        return
    if v.wait[e, i] > prm.courtesy_wait and v.speed[e, i] < STOPPED:
        s.courteous[e, m] = 1
        return
    left = net.el_len[el] - v.pos[e, i]
    if stops_at_light(net, prm, sig, v, e, i, m, left):
        return
    if committed(prm, v.speed[e, i], left):
        wp.atomic_add(s.occupied, e, m, 1)
    wp.atomic_min(s.arrival, e, m, left / wp.max(v.speed[e, i], 3.0))


@wp.func
def follow(prm: Params, a: float, headway: float, desired: float, speed: float, gap: float, dv: float) -> float:
    """Intelligent Driver Model."""
    want = prm.min_gap + wp.max(0.0, speed * headway + speed * dv / (2.0 * wp.sqrt(a * prm.decel)))
    ratio = speed / desired
    close = want / wp.max(gap, 0.1)
    return a * (1.0 - ratio * ratio * ratio * ratio - close * close)


@wp.func
def leader(net: Net, v: Vehicles, s: Scratch, e: int, i: int) -> wp.vec2:
    """Distance to the vehicle ahead along the planned path, and its speed."""
    el = v.el[e, i]
    x = v.pos[e, i]
    found = ahead_on(net, v, s, e, el, int(x / CELL) + 1, x)
    if found[0] >= FAR:
        found = ahead_after(net, v, s, e, i, el, x)
    if el < net.n_lanes and s.overhang[e, el] != NOBODY:
        # A vehicle turning elsewhere still blocks the lane with its rear.
        o = s.overhang[e, el] % PACK
        rear = net.el_len[el] + v.pos[e, o] - v.length[e, o] - x
        if rear < found[0]:
            return wp.vec2(rear, v.speed[e, o])
    return found


@wp.func
def next_element(net: Net, v: Vehicles, e: int, i: int) -> int:
    """Element that follows on the planned path, or -1."""
    el = v.el[e, i]
    if el < net.n_lanes:
        return v.plan[e, i]
    return net.el_to[el]


@wp.func
def ahead_on(net: Net, v: Vehicles, s: Scratch, e: int, el: int, k0: int, x: float) -> wp.vec2:
    c0 = net.el_cell0[el]
    n = net.el_cell0[el + 1] - c0
    for k in range(k0, wp.min(n, k0 + LOOK)):
        o = s.cell[e, c0 + k]
        if o >= 0:
            return wp.vec2(v.pos[e, o] - v.length[e, o] - x, v.speed[e, o])
    return wp.vec2(FAR, 0.0)


@wp.func
def ahead_after(net: Net, v: Vehicles, s: Scratch, e: int, i: int, el: int, x: float) -> wp.vec2:
    """Continues the search on the next two elements of the path."""
    base = float(net.el_len[el] - x)
    nxt = int(next_element(net, v, e, i))
    for _ in range(2):
        if nxt < 0 or base > float(LOOK) * CELL:
            break
        found = ahead_on(net, v, s, e, nxt, 0, -base)
        if found[0] < FAR:
            return found
        base += net.el_len[nxt]
        if nxt < net.n_lanes:
            break
        nxt = net.el_to[nxt]
    return wp.vec2(FAR, 0.0)


@wp.func
def may_enter(net: Net, prm: Params, city: City, v: Vehicles, s: Scratch, e: int, i: int) -> bool:
    """Decides at the stop line whether the planned movement is free. The light is checked before."""
    m = v.plan[e, i]
    to = net.el_to[m]
    # Room to leave the junction, if the last vehicle ahead brakes to a stop.
    if s.tail[e, to] != NOBODY:
        last = s.tail[e, to] % PACK
        stop = v.pos[e, last] + v.speed[e, last] * v.speed[e, last] / (2.0 * prm.decel)
        room = stop - v.length[e, last] - 0.1 * float(s.inbound[e, to])
        if room < v.length[e, i] + prm.min_gap:
            u = wp.randf(stream(city.seed[e], v.uid[e, i], R_BLOCK, v.hops[e, i]))
            if u >= prm.block_junction_prob:
                return False
    waited = v.wait[e, i] > prm.courtesy_wait
    for k in range(net.conf0[m], net.conf0[m + 1]):
        other = net.conf_other[k]
        if s.occupied[e, other] > 0:
            return False
        gives_way = net.conf_yield[k] == 1
        if gives_way and s.arrival[e, other] < v.gap[e, i]:
            return False
        # Stopped traffic with priority lets others in after a while. Conflicting movements then
        # enter in turn, never in the same step.
        contested = waited or (gives_way and s.courteous[e, other] == 1)
        if same_light(net, m, other) and contested and city.step[e] % net.el_turns[m] != net.el_turn[m]:
            return False
    walk = net.el_walk[m]
    # Do not wait for pedestrians in front of oncoming traffic.
    return not (walk >= 0 and s.walking[e, walk] > 0 and yields(net, m))


@wp.func
def same_light(net: Net, a: int, b: int) -> bool:
    return net.el_group[a] == net.el_group[b]


@wp.func
def yields(net: Net, m: int) -> bool:
    for k in range(net.conf0[m], net.conf0[m + 1]):
        if net.conf_yield[k] == 1 and same_light(net, m, net.conf_other[k]):
            return True
    return False


@wp.func
def rushes(net: Net, prm: Params, city: City, sig: Signals, v: Vehicles, e: int, i: int, m: int, left: float) -> bool:
    """Some drivers speed up when they see a light they may still catch."""
    if m < 0 or left > prm.light_sight or net.el_group[m] < 0:
        return False
    if sig.light[e, net.el_junction[m], net.el_group[m]] == RED:
        return False
    return wp.randf(stream(city.seed[e], v.uid[e, i], R_DRIVER, 7)) < prm.rush_share


@wp.kernel
def drive(
    net: Net,
    prm: Params,
    city: City,
    sig: Signals,
    s: Scratch,
    v: Vehicles,
    pos: wp.array2d(dtype=wp.float32),
    speed: wp.array2d(dtype=wp.float32),
    el_out: wp.array2d(dtype=wp.int32),
):
    """Car following, reaction to lights, conflicts and pedestrians. Writes the new state apart."""
    e, i = wp.tid()
    el = v.el[e, i]
    el_out[e, i] = el
    if el < 0:
        return
    dt = prm.dt
    x = v.pos[e, i]
    sp = v.speed[e, i]
    a_max = v.accel[e, i]
    end = net.el_len[el]
    desired = float(net.el_free[el] * v.factor[e, i])
    m = int(-1)
    if el < net.n_lanes:
        m = v.plan[e, i]

    if rushes(net, prm, city, sig, v, e, i, m, end - x):
        desired *= 1.0 + prm.rush_gain

    ahead = leader(net, v, s, e, i)
    limit = float(ahead[0] - 0.3)  # hard limit: never touch where the leader was
    acc = float(follow(prm, a_max, v.headway[e, i], desired, sp, ahead[0], sp - ahead[1]))

    # Slow down before a slower element.
    nxt = next_element(net, v, e, i)
    if nxt >= 0:
        slower = net.el_free[nxt] * v.factor[e, i]
        reach = wp.sqrt(slower * slower + 2.0 * prm.decel * wp.max(0.0, end - x))
        if sp > reach:
            acc = wp.min(acc, -(sp - reach) / dt)

    # Where to stop, if anywhere.
    stop = float(FAR)
    left = end - x
    if el < net.n_lanes and net.lane_nm[el] > 0:
        if m < 0:  # wrong lane for the next edge
            stop = left
        elif stops_at_light(net, prm, sig, v, e, i, m, left) or still_reacting(net, prm, sig, v, e, i, m):
            stop = left
        elif left < sp * sp / (2.0 * prm.decel) + 8.0 and not committed(prm, sp, left):
            if not may_enter(net, prm, city, v, s, e, i):
                stop = left
    elif net.el_walk[el] >= 0:
        line = end - CROSSWALK - x
        if s.walking[e, net.el_walk[el]] > 0 and line > -1.0 and sp * sp < 12.0 * wp.max(line, 0.1):
            stop = wp.max(line, 0.0)
    if stop < FAR:
        # The gap is measured to the line itself, drivers stop close to it.
        acc = wp.min(acc, follow(prm, a_max, 0.5, desired, sp, stop + prm.min_gap - 0.5, sp))
        limit = wp.min(limit, stop - 0.1)  # reaching the end means entering the junction

    if sp < STOPPED and acc > 0.0 and v.lapse[e, i] > 0.0 and v.wait[e, i] > BORED:
        v.lapse[e, i] = v.lapse[e, i] - dt
        acc = -prm.max_braking

    if sp > 0.5:
        noise = wp.randn(stream(city.seed[e], v.uid[e, i], R_NOISE, city.step[e]))
        acc += noise * wp.sqrt(prm.noise / dt)
    new = float(wp.max(0.0, sp + wp.clamp(acc, -prm.max_braking, a_max) * dt))
    move = wp.clamp(0.5 * (sp + new) * dt, 0.0, wp.max(0.0, limit))
    if move < 0.5 * (sp + new) * dt - 1.0e-4:
        new = wp.min(new, move / dt)
    x = x + move

    # Passing the end of the element.
    if x >= end:
        if el >= net.n_lanes:
            el_out[e, i] = net.el_to[el]
            x -= end
        elif m >= 0:
            el_out[e, i] = m
            x -= end
        elif net.lane_nm[el] == 0:
            el_out[e, i] = -2  # leaves the network, freed by ``settle``
        else:
            x = end - 0.01
    pos[e, i] = x
    speed[e, i] = new
    v.moved[e, i] = move


@wp.func
def distraction(prm: Params, state: wp.uint32) -> float:
    if wp.randf(state) >= prm.distraction_share:
        return 0.0
    return wp.min(10.0, -prm.distraction_delay * wp.log(1.0 - wp.randf(state)))


@wp.func
def consumption(prm: Params, speed: float, acceleration: float) -> wp.vec2:
    """Power taken from the tank of a petrol car, and from the battery of an electric one, W."""
    force = prm.mass * (prm.inertia * acceleration + 9.81 * prm.rolling) + 0.6 * prm.drag_area * speed * speed
    wheels = float(0.0)
    if speed > 0.1:
        wheels = force * speed
    if wheels < 0.0:  # injection is cut, the electric car recovers part of the energy
        return wp.vec2(0.0, prm.auxiliary + wheels * prm.regeneration)
    return wp.vec2(prm.idling + wheels / prm.engine, prm.auxiliary + wheels / prm.motor)


@wp.kernel
def settle(
    net: Net,
    prm: Params,
    src: Source,
    city: City,
    v: Vehicles,
    pos: wp.array2d(dtype=wp.float32),
    speed: wp.array2d(dtype=wp.float32),
    el_new: wp.array2d(dtype=wp.int32),
    total: wp.array2d(dtype=wp.float32),
    waits: wp.array2d(dtype=wp.int32),
    left: wp.array2d(dtype=wp.int32),
):
    """Commits the new state, updates the route and the personal counters, and logs the trip."""
    e, i = wp.tid()
    old = v.el[e, i]
    if old < 0:
        return
    el = el_new[e, i]
    if el != old and old < net.n_lanes:
        wp.atomic_add(left, e, old, 1)
        if el >= net.n_lanes and net.el_group[el] >= 0:
            wp.atomic_add(total, e, M_CROSSED, 1.0)
            if speed[e, i] > net.el_speed[old] + TOLERANCE:
                wp.atomic_add(total, e, M_CROSSED_FAST, 1.0)
    dt = prm.dt
    sp = speed[e, i]
    use = consumption(prm, 0.5 * (sp + v.speed[e, i]), (sp - v.speed[e, i]) / dt)
    wp.atomic_add(total, e, M_DISTANCE, v.moved[e, i])
    wp.atomic_add(total, e, M_PETROL, use[0] * dt * 1.0e-6)
    wp.atomic_add(total, e, M_ELECTRICITY, use[1] * dt * 1.0e-6)
    now = float(city.step[e] + 1) * dt
    wp.atomic_add(total, e, M_DELAY, dt - v.moved[e, i] / (net.el_free[old] * v.factor[e, i]))
    if sp < STOPPED:
        if v.wait[e, i] == 0.0 and v.speed[e, i] >= STOPPED:
            wp.atomic_add(total, e, M_STOPS, 1.0)
            v.lapse[e, i] = distraction(prm, stream(city.seed[e], v.uid[e, i], R_LAPSE, city.step[e]))
        v.wait[e, i] = v.wait[e, i] + dt
        v.waited[e, i] = v.waited[e, i] + dt
        wp.atomic_add(total, e, M_WAIT, dt)
    elif sp > 1.0:
        v.wait[e, i] = 0.0
    if el == -2:
        wp.atomic_add(total, e, M_ARRIVED, 1.0)
        wp.atomic_add(total, e, M_TRAVEL, now - v.start[e, i])
        wp.atomic_add(waits, e, wp.min(int(v.waited[e, i] / WAIT_BIN), WAIT_BINS - 1), 1)
        v.el[e, i] = -1
        return
    v.el[e, i] = el
    v.pos[e, i] = pos[e, i]
    v.speed[e, i] = sp
    v.lane_age[e, i] = v.lane_age[e, i] + dt
    if el >= net.n_lanes:
        v.last_move[e, i] = el
        return
    edge = net.el_edge[el]
    if el != old:  # just left a junction
        v.hops[e, i] = v.hops[e, i] + 1
        v.lane_age[e, i] = 0.0
    nxt = v.next_edge[e, i]
    if el != old or (nxt >= 0 and city.closed[e, nxt] == 1):
        v.next_edge[e, i] = pick_edge(net, src, city, e, edge, v.uid[e, i], v.dest[e, i], v.hops[e, i])
    # Stuck in the wrong lane: take a turn this lane offers.
    if nxt >= 0 and v.plan[e, i] < 0 and v.wait[e, i] > prm.give_up_wait and net.el_len[el] - v.pos[e, i] < 10.0:
        for m in range(net.lane_m0[el], net.lane_m0[el] + net.lane_nm[el]):
            to = net.el_edge[net.el_to[m]]
            if city.closed[e, to] == 0:
                v.next_edge[e, i] = to
                wp.atomic_add(total, e, M_MISSED, 1.0)
                break
    v.plan[e, i] = movement_to(net, el, v.next_edge[e, i])


@wp.func
def claimed_cells(net: Net, prm: Params, lane: int, x: float, rear: float) -> wp.vec2i:
    """Range of cells a vehicle needs in its new lane. Only one vehicle can win each cell."""
    c0 = net.el_cell0[lane]
    low = c0 + wp.max(0, int((rear - prm.margin) / CELL))
    high = wp.min(net.el_cell0[lane + 1], c0 + int((x + prm.margin) / CELL) + 1)
    return wp.vec2i(low, high)


@wp.func
def lane_quality(net: Net, lane: int, nxt: int, after: int) -> int:
    """0 if the lane does not lead to ``nxt``, 1 if it does, 2 if it also suits the street after it."""
    m = movement_to(net, lane, nxt)
    if m < 0:
        return 0
    if after < 0 or movement_to(net, net.el_to[m], after) >= 0:
        return 2
    return 1


@wp.kernel
def ask_lane(net: Net, prm: Params, src: Source, city: City, v: Vehicles, s: Scratch):
    """Picks a neighbouring lane when it is needed or clearly faster, and claims the room."""
    e, i = wp.tid()
    s.want[e, i] = -1
    el = v.el[e, i]
    if el < 0 or el >= net.n_lanes:
        return
    x = v.pos[e, i]
    rear = x - v.length[e, i]
    left = net.el_len[el] - x
    if rear < ENTRY_ROOM or left < 1.0:
        return
    nxt = v.next_edge[e, i]
    needed = nxt >= 0 and v.plan[e, i] < 0
    edge = net.el_edge[el]
    first = net.edge_lane0[edge]
    last = first + net.edge_lanes[edge]
    if last - first == 1:
        return
    after = int(-1)
    quality = int(2)
    if nxt >= 0:
        # Drivers know their route: they also prepare the junction after the next one.
        after = pick_edge(net, src, city, e, nxt, v.uid[e, i], v.dest[e, i], v.hops[e, i] + 1)
        quality = lane_quality(net, el, nxt, after)
    target = int(-1)
    if quality < 2:
        best = int(quality * 1000)
        for lane in range(first, last):
            score = lane_quality(net, lane, nxt, after) * 1000 - wp.abs(lane - el)
            if lane != el and score > best:
                best = score
                target = el + wp.sign(lane - el)
        # Never leave a lane that leads to the next street through one that does not.
        if target >= 0 and quality == 1 and movement_to(net, target, nxt) < 0:
            target = -1
    if target < 0 and not needed and v.lane_age[e, i] > prm.cooldown and left > 20.0:
        k = int(x / CELL) + 1
        mine = ahead_on(net, v, s, e, el, k, x)
        gain = float(prm.min_gain)
        for side in range(2):
            lane = el + 1 - 2 * side
            if lane < first or lane >= last or (nxt >= 0 and lane_quality(net, lane, nxt, after) < quality):
                continue
            other = ahead_on(net, v, s, e, lane, k, x)
            if other[0] - mine[0] > gain and mine[0] < prm.crowded_gap:
                gain = other[0] - mine[0]
                target = lane
    if target < 0:
        return

    # Room in the target lane, now.
    c0 = net.el_cell0[target]
    n = net.el_cell0[target + 1] - c0
    k = int(x / CELL)
    headway = prm.rear_headway
    if needed and left < prm.urgent_distance:
        headway = 0.5 * prm.rear_headway
    for c in range(wp.max(0, k - 12), wp.min(n, k + 4)):
        o = s.cell[e, c0 + c]
        if o < 0:
            continue
        if v.pos[e, o] > x:
            closing = wp.max(0.0, v.speed[e, i] - v.speed[e, o])
            if v.pos[e, o] - v.length[e, o] - x < prm.margin + prm.front_headway * closing:
                return
        elif rear - v.pos[e, o] < prm.margin + headway * v.speed[e, o]:
            return
    s.want[e, i] = target
    cells = claimed_cells(net, prm, target, x, rear)
    for c in range(cells[0], cells[1]):
        wp.atomic_min(s.claim, e, c, i)


@wp.kernel
def change_lane(net: Net, prm: Params, v: Vehicles, s: Scratch):
    """Moves the vehicles that won every cell they claimed."""
    e, i = wp.tid()
    target = s.want[e, i]
    if target < 0:
        return
    x = v.pos[e, i]
    cells = claimed_cells(net, prm, target, x, x - v.length[e, i])
    for c in range(cells[0], cells[1]):
        if s.claim[e, c] != i:
            return
    v.el[e, i] = target
    v.lane_age[e, i] = 0.0
    v.plan[e, i] = movement_to(net, target, v.next_edge[e, i])


@wp.kernel
def insert(
    net: Net,
    prm: Params,
    src: Source,
    city: City,
    v: Vehicles,
    s: Scratch,
    total: wp.array2d(dtype=wp.float32),
):
    """Draws arrivals and lets at most one vehicle in per entry. One thread per city."""
    e = wp.tid()
    seed = city.seed[e]
    now = float(city.step[e] + 1) * prm.dt
    n_due = src.due.shape[2]
    slot = int(0)
    for o in range(src.edge.shape[0]):
        # Arrivals follow a Poisson process whose rate varies in time (thinning). They never
        # look at the state of the city, so every controller faces the same demand.
        today = positive(stream(seed, o, R_ARRIVAL, 1 << 30), 1.0, src.variation)
        peak = src.peak[o] * src.scale[e, o] * today
        for _ in range(8):
            t = src.next_time[e, o]
            if t > now:
                break
            draw = src.draws[e, o]
            rnd = stream(seed, o, R_ARRIVAL, draw)
            src.draws[e, o] = draw + 1
            src.next_time[e, o] = t - wp.log(1.0 - wp.randf(rnd)) / wp.max(peak, 1.0e-9)
            b = wp.min(int((city.start[e] + t) / prm.bin_seconds), src.rate.shape[1] - 1)
            if draw > 0 and wp.randf(rnd) * src.peak[o] < src.rate[o, b]:
                if src.arrivals[e, o] - src.inserted[e, o] < n_due:
                    src.due[e, o, src.arrivals[e, o] % n_due] = t
                    src.arrivals[e, o] = src.arrivals[e, o] + 1
                else:
                    wp.atomic_add(total, e, M_DROPPED, 1.0)

        waiting = src.arrivals[e, o] - src.inserted[e, o]
        if waiting <= 0:
            continue
        wp.atomic_add(total, e, M_OUTSIDE, float(waiting) * prm.dt)
        edge = src.edge[o]
        if city.closed[e, edge] == 1:
            continue
        number = src.inserted[e, o]
        uid = number * src.edge.shape[0] + o

        dest = int(-1)
        if src.use_od == 1:
            b = wp.min(int((city.start[e] + now) / prm.bin_seconds), src.od.shape[0] - 1)
            drawn = wp.sample_cdf(stream(seed, uid, R_ROUTE, 1000), src.od[b, o])
            dest = wp.min(drawn, src.od.shape[2] - 1)
        nxt = pick_edge(net, src, city, e, edge, uid, dest, 0)

        # The emptiest lane that serves the next edge, or any other rather than block the entry.
        best = int(-1)
        best_room = float(0.0)
        best_score = float(0.0)
        for lane in range(net.edge_lane0[edge], net.edge_lane0[edge] + net.edge_lanes[edge]):
            room = float(net.el_len[lane])
            if s.tail[e, lane] != NOBODY:
                room = packed_position(s.tail[e, lane])
            score = float(room)
            if nxt < 0 or movement_to(net, lane, nxt) >= 0:
                score += FAR
            if room > ENTRY_ROOM and score > best_score:
                best = lane
                best_room = room
                best_score = score
        if best < 0:
            continue
        while slot < v.el.shape[1] and v.el[e, slot] != -1:
            slot += 1
        if slot >= v.el.shape[1]:
            wp.atomic_add(total, e, M_FULL, 1.0)
            return

        v.uid[e, slot] = uid
        v.length[e, slot] = prm.length + prm.length_std * wp.clamp(wp.randn(stream(seed, uid, R_DRIVER, 0)), -1.5, 1.5)
        v.accel[e, slot] = positive(stream(seed, uid, R_DRIVER, 1), prm.accel, prm.accel_cv)
        v.headway[e, slot] = positive(stream(seed, uid, R_DRIVER, 2), prm.headway, prm.headway_cv)
        v.factor[e, slot] = positive(stream(seed, uid, R_DRIVER, 3), 1.0, prm.speed_factor_cv)
        v.reaction[e, slot] = positive(stream(seed, uid, R_DRIVER, 4), prm.reaction, prm.reaction_cv)
        v.yellow_decel[e, slot] = positive(stream(seed, uid, R_DRIVER, 5), prm.yellow_decel, prm.yellow_decel_cv)
        v.gap[e, slot] = positive(stream(seed, uid, R_DRIVER, 6), prm.critical_gap, prm.critical_gap_cv)
        v.pos[e, slot] = v.length[e, slot]
        # Enter at a speed that allows a comfortable stop behind the last vehicle.
        room = wp.max(0.0, best_room - v.length[e, slot] - prm.min_gap)
        v.speed[e, slot] = wp.min(net.el_free[best] * v.factor[e, slot], wp.sqrt(2.0 * room) * 0.7)
        v.moved[e, slot] = 0.0
        v.dest[e, slot] = dest
        v.next_edge[e, slot] = nxt
        v.plan[e, slot] = movement_to(net, best, nxt)
        v.last_move[e, slot] = -1
        v.hops[e, slot] = 0
        v.start[e, slot] = src.due[e, o, number % n_due]
        v.wait[e, slot] = 0.0
        v.waited[e, slot] = now - v.start[e, slot]
        v.lane_age[e, slot] = 0.0
        v.lapse[e, slot] = 0.0
        v.el[e, slot] = best
        src.inserted[e, o] = number + 1
        wp.atomic_add(total, e, M_ENTERED, 1.0)
