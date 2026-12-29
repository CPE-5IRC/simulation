"""True load of every junction, for rewards and evaluation. Controllers never see it."""

import warp as wp

from .types import Net, Source, Vehicles, Walkers


@wp.kernel
def count_lost(net: Net, v: Vehicles, lost: wp.array2d(dtype=wp.float32)):
    """Seconds lost each second by the vehicles of every junction, one for a stopped vehicle.

    The same definition as the delay of the metrics, so that a reward and a result speak of the same thing.
    """
    e, i = wp.tid()
    el = v.el[e, i]
    if el >= 0 and net.el_junction[el] >= 0:
        wp.atomic_add(lost, e, net.el_junction[el], 1.0 - v.speed[e, i] / (net.el_free[el] * v.factor[e, i]))


@wp.kernel
def count_waiting(net: Net, src: Source, w: Walkers, outside: wp.array2d(dtype=wp.float32),
                  walkers: wp.array2d(dtype=wp.float32)):  # fmt: skip
    """Pedestrians waiting and vehicles kept outside, per junction. One thread per city."""
    e = wp.tid()
    for j in range(net.n_junctions):
        outside[e, j] = 0.0
        walkers[e, j] = 0.0
    for o in range(src.edge.shape[0]):
        j = net.el_junction[net.edge_lane0[src.edge[o]]]
        if j >= 0:
            outside[e, j] = outside[e, j] + float(src.arrivals[e, o] - src.inserted[e, o])
    for c in range(net.n_walks):
        for k in range(w.x.shape[2]):
            if w.x[e, c, k] == -1.0:
                walkers[e, net.walk_junction[c]] = walkers[e, net.walk_junction[c]] + 1.0
