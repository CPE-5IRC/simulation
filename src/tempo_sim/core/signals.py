"""Local controller of every junction.

The local controller belongs to the city, like a real cabinet. It applies the safety rules, refuses
unsafe orders and falls back to a fixed plan when orders stop. No remote controller can bypass it.
"""

import warp as wp

from .types import GREEN, M_FORCED, M_REFUSED, RED, YELLOW, Net, Params, Signals, Vehicles

NO_ORDER = -1


@wp.func
def next_deadline(net: Net, prm: Params, sig: Signals, e: int, j: int, after: int, waiting_only: bool) -> int:
    """Red group with the closest deadline, among those ranked after ``after``.

    Returns ``steps_left * groups + group``, which sorts by deadline then index, or -1.
    """
    n = net.n_groups[j]
    best = int(-1)
    for g in range(n):
        if sig.light[e, j, g] == GREEN or (waiting_only and sig.wait[e, j, g] == 0):
            continue
        limit = prm.max_wait_steps
        if net.group_ped[j, g] == 1:
            limit = prm.max_wait_ped_steps
        key = wp.max(0, limit - sig.wait[e, j, g]) * n + g
        if key > after and (best < 0 or key < best):
            best = key
    return best


@wp.func
def can_serve_all(net: Net, prm: Params, sig: Signals, e: int, j: int, start: int, delay: int) -> bool:
    """Checks that every red group can still turn green in time, closest deadline first.

    ``start`` is the phase that will be green in ``delay`` steps, with its minimum green to follow.
    Groups nobody has called yet are counted too: a user may arrive at any moment.
    """
    n = net.n_groups[j]
    t = int(delay)
    phase = int(start)
    key = int(-1)
    for _ in range(n):
        key = next_deadline(net, prm, sig, e, j, key, False)
        if key < 0:
            return True
        g = key % n
        if net.phase_green[j, phase, g] == 0:
            following = net.group_phase[j, g]
            t += net.min_green[j, phase] + 1 + net.change_steps[j, phase, following]
            phase = following
        if t > key / n:
            return False
    return True


@wp.func
def refresh(net: Net, prm: Params, sig: Signals, e: int, j: int):
    """Orders the local controller would accept at the next step."""
    now = sig.phase[e, j]
    for p in range(net.n_phases[j]):
        ok = int(0)
        if sig.change[e, j] > 0:
            ok = int(p == sig.target[e, j])
        elif p == now:
            ok = int(1)
        elif sig.timer[e, j] >= net.min_green[j, now]:
            ok = int(can_serve_all(net, prm, sig, e, j, p, net.change_steps[j, now, p]))
        if p == net.rest[j] and p != now and sig.near[e, j] == 1:
            ok = 0  # a light never turns red in front of someone only to rest
        sig.allowed[e, j, p] = ok


@wp.kernel
def start(net: Net, prm: Params, sig: Signals, mask: wp.array(dtype=wp.int32)):
    """Puts the chosen cities at the start of their plan, once their state is back to zero.

    A city follows its plan until the first order.
    """
    e, j = wp.tid()
    if mask[e] == 0:
        return
    first = net.plan_phase[j]
    sig.phase[e, j] = first
    sig.timer[e, j] = net.plan_timer[j]
    sig.silence[e, j] = prm.watchdog_steps
    for g in range(net.n_groups[j]):
        sig.light[e, j, g] = net.phase_green[j, first, g]
    sig.allowed[e, j, 0] = 1  # the only order a junction without lights accepts
    refresh(net, prm, sig, e, j)


@wp.kernel
def call_vehicles(net: Net, prm: Params, v: Vehicles, sig: Signals):
    """A vehicle close to the stop line asks for its light.

    When the junction rests in red, a vehicle that arrives asks for it earlier, but only once it
    respects the limit: a fast one has to slow down first (Cerema, sheet 37, 2021).
    """
    e, i = wp.tid()
    el = v.el[e, i]
    if el < 0 or el >= net.n_lanes:
        return
    m = v.plan[e, i]
    if m < 0 or net.el_group[m] < 0:
        return
    j = net.el_junction[m]
    left = net.el_len[el] - v.pos[e, i]
    speed = v.speed[e, i]
    if left < prm.camera_range:
        sig.near[e, j] = 1
    waiting = left < prm.call_distance and speed < 1.0
    arriving = left < prm.rest_anticipation * net.el_speed[el] and speed <= net.el_speed[el]
    if waiting or (arriving and sig.phase[e, j] == net.rest[j]):
        sig.call[e, j, net.el_group[m]] = 1


@wp.func
def longest_call(net: Net, sig: Signals, e: int, j: int) -> int:
    """Group that has been asking for its light the longest, or -1."""
    best = int(-1)
    for g in range(net.n_groups[j]):
        if sig.call[e, j, g] == 1 and (best < 0 or sig.wait[e, j, g] > sig.wait[e, j, best]):
            best = g
    return best


@wp.kernel
def run_signals(
    net: Net,
    prm: Params,
    sig: Signals,
    orders: wp.array2d(dtype=wp.int32),
    total: wp.array2d(dtype=wp.float32),
):
    """One step of the local controller. ``orders`` holds a phase, or NO_ORDER for silence."""
    e, j = wp.tid()
    if net.n_phases[j] == 0:
        return
    order = int(orders[e, j])

    # Watchdog.
    if order == NO_ORDER:
        sig.silence[e, j] = sig.silence[e, j] + 1
        sig.healthy[e, j] = 0
        if sig.silence[e, j] >= prm.watchdog_steps:
            sig.fallback[e, j] = 1
    else:
        sig.silence[e, j] = 0
        if sig.fallback[e, j] == 1:
            sig.healthy[e, j] = sig.healthy[e, j] + 1
            if sig.healthy[e, j] >= prm.recovery_steps:
                sig.fallback[e, j] = 0
                sig.healthy[e, j] = 0

    now = sig.phase[e, j]
    if sig.change[e, j] == 0:
        wish = int(now)
        ready = sig.timer[e, j] >= net.min_green[j, now]
        called = int(-1)
        if now == net.rest[j]:
            called = longest_call(net, sig, e, j)
        if called >= 0:
            wish = net.group_phase[j, called]
        elif sig.fallback[e, j] == 1:
            if sig.timer[e, j] >= net.plan_green[j, now]:
                wish = (now + 1) % net.n_plan[j]
        elif order != NO_ORDER and order != now:
            if order >= 0 and order < net.n_phases[j] and sig.allowed[e, j, order] == 1:
                wish = order
            else:
                wp.atomic_add(total, e, M_REFUSED, 1.0)
        if ready and wish == now and not can_serve_all(net, prm, sig, e, j, now, 1 - net.min_green[j, now]):
            key = next_deadline(net, prm, sig, e, j, -1, True)
            if key >= 0:
                wish = net.group_phase[j, key % net.n_groups[j]]
                wp.atomic_add(total, e, M_FORCED, 1.0)
        if wish != now:
            sig.target[e, j] = wish
            sig.change[e, j] = net.change_steps[j, now, wish] + 1
        else:
            sig.timer[e, j] = sig.timer[e, j] + 1

    if sig.change[e, j] > 0:
        sig.change[e, j] = sig.change[e, j] - 1
        if sig.change[e, j] == 0:
            sig.phase[e, j] = sig.target[e, j]
            sig.timer[e, j] = 0
    sig.phase_time[e, j] = float(wp.max(0, sig.timer[e, j])) * prm.dt

    # Lights.
    phase = sig.phase[e, j]
    target = sig.target[e, j]
    spent_all = net.change_steps[j, phase, target] + 1 - sig.change[e, j]
    for g in range(net.n_groups[j]):
        light = int(net.phase_green[j, phase, g])
        if sig.change[e, j] > 0 and light == GREEN and net.phase_green[j, target, g] == 0:
            spent = spent_all - net.hold_steps[j, phase, target, g]
            if spent > 0:
                light = RED
                if net.group_ped[j, g] == 0 and spent <= prm.yellow_steps:
                    light = YELLOW
        if light == sig.light[e, j, g]:
            sig.age[e, j, g] = sig.age[e, j, g] + 1
        else:
            sig.light[e, j, g] = light
            sig.age[e, j, g] = 0
        if light == GREEN:
            sig.wait[e, j, g] = 0
        elif sig.wait[e, j, g] > 0 or sig.call[e, j, g] == 1:
            sig.wait[e, j, g] = sig.wait[e, j, g] + 1
    refresh(net, prm, sig, e, j)
