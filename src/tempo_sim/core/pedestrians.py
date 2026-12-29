"""Pedestrians: arrivals, waiting and crossing."""

import warp as wp

from .types import (
    GREEN,
    M_WALK_MAX,
    M_WALK_WAIT,
    M_WALKED,
    R_WALK,
    City,
    Net,
    Params,
    Scratch,
    Signals,
    Source,
    Walkers,
    stream,
)


@wp.kernel
def walk(
    net: Net,
    prm: Params,
    src: Source,
    city: City,
    sig: Signals,
    w: Walkers,
    s: Scratch,
    total: wp.array2d(dtype=wp.float32),
):
    """Pedestrians arrive, wait for the green, then cross. They never start on red."""
    e, c = wp.tid()
    seed = city.seed[e]
    now = float(city.step[e]) * prm.dt
    j = net.walk_junction[c]
    g = net.walk_group[c]
    green = g < 0 or sig.light[e, j, g] == GREEN
    b = wp.min(int((city.start[e] + now) / prm.bin_seconds), src.walk_rate.shape[1] - 1)
    arriving = wp.randf(stream(seed, c, R_WALK, 2 * city.step[e])) < src.walk_rate[c, b] * src.walk_scale[e] * prm.dt
    crossing = int(0)
    waiting = int(0)
    for k in range(w.x.shape[2]):
        x = w.x[e, c, k]
        if x < -1.5:
            if arriving:
                arriving = False
                rnd = stream(seed, c, R_WALK, 2 * w.count[e, c] + 1)
                w.count[e, c] = w.count[e, c] + 1
                w.speed[e, c, k] = wp.max(1.0, prm.walk_speed + prm.walk_speed_std * wp.randn(rnd))
                w.wait[e, c, k] = 0.0
                w.x[e, c, k] = -1.0
                waiting += 1
            continue
        if x < 0.0:
            if green:
                wp.atomic_add(total, e, M_WALKED, 1.0)
                wp.atomic_add(total, e, M_WALK_WAIT, w.wait[e, c, k])
                wp.atomic_max(total, e, M_WALK_MAX, w.wait[e, c, k])
                x = float(0.0)
            else:
                w.wait[e, c, k] = w.wait[e, c, k] + prm.dt
                waiting += 1
        if x >= 0.0:
            x = x + w.speed[e, c, k] * prm.dt
            crossing += 1
            if x >= net.walk_len[c]:
                x = float(-2.0)
        w.x[e, c, k] = x
    s.walking[e, c] = crossing
    if waiting > 0 and g >= 0:
        sig.call[e, j, g] = 1
        sig.near[e, j] = 1
