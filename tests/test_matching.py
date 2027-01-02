from dataclasses import replace

import pytest

from tempo_simulator.matching import Matcher, Road
from tempo_simulator.mobile import Position


def point(x, y, bearing=90):
    return Position("sample", 1, 2, 2, x, y, 0, 10, bearing)


def test_direction_static_only_and_ambiguous():
    east = Road("east", "j", True, ((0, 0), (100, 0)), 3.2, 100)
    west = Road("west", "gate", False, ((100, 0), (0, 0)), 3.2, 100)
    m = Matcher([east, west])
    p = point(45, 0)
    a = m.match(p, 2)
    assert (
        a.edge == "east"
        and a.signal
        and a.downstream == "j"
        and a.remaining_m == pytest.approx(55)
    )
    b = m.match(point(45, 0, 270), 2)
    assert b.edge == "west" and not b.signal and b.remaining_m == pytest.approx(45)
    assert m.match(replace(p, speed_mps=0), 2) is None
    assert m.match(replace(p, bearing_deg=None), 2) is None
    assert m.match(replace(p, trip_id="other", sequence=5), 2) == a


def test_distance_follows_bend_and_cap_wraps():
    m = Matcher([Road("turn", "j", True, ((-50, -20), (0, -20), (0, 30)), 6.4, 100)])
    assert m.match(point(-25, -20), 2).remaining_m == 75
    assert m.match(point(0, 10, 359), 2).remaining_m == pytest.approx(20)
    assert m.match(point(0, 31, 0), 2) is None
    assert m.match(point(-15, 3), 2) is None


def test_parallel_and_unusable_fixes():
    m = Matcher([Road(str(y), "j", True, ((0, y), (80, y)), 3.2, 80) for y in (0, 8)])
    p = point(50, 0)
    assert m.match(replace(p, y_m=4, accuracy_m=5), 2) is None
    assert m.match(replace(p, accuracy_m=25), 2) is None
    assert m.match(replace(p, received_s=5), 4) is None
    assert m.match(p, 13) is None
    assert m.match(replace(p, bearing_deg=270), 2) is None
