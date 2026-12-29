"""What a controller may see: camera zones, loops and pedestrian counts, with their defects."""

import warp as wp

from .types import ENTRANCE, FAR, R_FAIL, R_SENSE, City, Net, Params, Reading, Vehicles, Walkers, stream


@wp.kernel
def clear_lanes(out: Reading):
    e, lane = wp.tid()
    out.stopped[e, lane] = 0.0
    out.moving[e, lane] = 0.0
    out.next_arrival[e, lane] = FAR
    out.fastest[e, lane] = 0.0
    for k in range(out.passages.shape[2]):
        out.passages[e, lane, k] = 0.0
        out.occupied[e, lane, k] = 0.0


@wp.kernel
def watch_lanes(net: Net, prm: Params, city: City, v: Vehicles, out: Reading):
    """Camera: vehicles in the zone of each lane. Some are missed, more often far away."""
    e, i = wp.tid()
    el = v.el[e, i]
    if el < 0 or el >= net.n_lanes or net.lane_nm[el] == 0:
        return
    left = net.el_len[el] - v.pos[e, i]
    if left > prm.camera_range:
        return
    miss = prm.miss_near
    if left > prm.far_from:
        miss = prm.miss_far
    glimpse = int(float(city.step[e]) * prm.dt / prm.hidden_time)
    if wp.randf(stream(city.seed[e], v.uid[e, i], R_SENSE, glimpse)) < miss:
        return
    if v.speed[e, i] < prm.stopped_speed:
        wp.atomic_add(out.stopped, e, el, 1.0)
    else:
        wp.atomic_add(out.moving, e, el, 1.0)
        wp.atomic_min(out.next_arrival, e, el, left / v.speed[e, i])
        wp.atomic_max(out.fastest, e, el, v.speed[e, i])


@wp.kernel
def count_loops(net: Net, v: Vehicles, distance: wp.array(dtype=wp.float32), out: Reading):
    """Loops: passages since the last reading, and whether a vehicle stands on the loop.

    A loop that does not fit in a short street is placed at its entrance.
    """
    e, i = wp.tid()
    el = v.el[e, i]
    if el < 0:
        return
    lane = int(el)
    x = float(v.pos[e, i])
    if el >= net.n_lanes:  # its rear may still be on the lane it left
        lane = net.el_from[el]
        x = x + net.el_len[lane]
    rear = x - v.length[e, i]
    for k in range(distance.shape[0]):
        if net.lane_nm[lane] == 0:
            continue
        at = wp.max(net.el_len[lane] - distance[k], wp.min(ENTRANCE, net.el_len[lane]))
        if x >= at and x - v.moved[e, i] < at:
            wp.atomic_add(out.passages, e, lane, k, 1.0)
        if x >= at and rear <= at:
            out.occupied[e, lane, k] = 1.0


@wp.kernel
def watch_walkers(w: Walkers, out: Reading):
    e, c = wp.tid()
    waiting = float(0.0)
    longest = float(0.0)
    for k in range(w.x.shape[2]):
        if w.x[e, c, k] == -1.0:
            waiting += 1.0
            longest = wp.max(longest, w.wait[e, c, k])
    out.walkers[e, c] = waiting
    out.walkers_wait[e, c] = longest


@wp.kernel
def fail_and_repair(city: City, fail: float, repair: float, down: wp.array2d(dtype=wp.int32)):
    """Two-state failure process, per lane. ``fail`` and ``repair`` are chances per reading."""
    e, lane = wp.tid()
    u = wp.randf(stream(city.seed[e], lane, R_FAIL, city.step[e]))
    if down[e, lane] == 0 and u < fail:
        down[e, lane] = 1
    elif down[e, lane] == 1 and u < repair:
        down[e, lane] = 0


@wp.kernel
def deliver(
    source: Reading, down: wp.array2d(dtype=wp.int32), period: float, out: Reading, age: wp.array2d(dtype=wp.float32)
):
    """Hands over a reading. A failed sensor keeps its last values, and their age grows.

    Passages are added up, as in the counter of a real loop. Those of a failed sensor are lost.
    """
    e, lane = wp.tid()
    if down[e, lane] == 1:
        age[e, lane] = age[e, lane] + period
        return
    age[e, lane] = 0.0
    out.stopped[e, lane] = source.stopped[e, lane]
    out.moving[e, lane] = source.moving[e, lane]
    out.next_arrival[e, lane] = source.next_arrival[e, lane]
    out.fastest[e, lane] = source.fastest[e, lane]
    for k in range(out.passages.shape[2]):
        out.passages[e, lane, k] = out.passages[e, lane, k] + source.passages[e, lane, k]
        out.occupied[e, lane, k] = source.occupied[e, lane, k]
