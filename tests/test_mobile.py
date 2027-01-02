import json
from pathlib import Path

import pytest

from tempo_simulator import generate
from tempo_simulator.control import run
from tempo_simulator.mobile import MobileConfig
from validation.validate_mobile import evaluate


@pytest.fixture
def junction(tmp_path):
    cfg = json.loads(Path("examples/isolated.json").read_text())
    folder = tmp_path / "junction"
    generate(cfg, folder)
    return folder


def test_sampling_replays_actual_crossings(junction):
    stats = run(junction, save=True, mobile=MobileConfig(25, 5, 0))
    study = evaluate(junction, seeds=[0])
    assert study["entries"] == stats["requested"] > 0
    values = study["coverage_percent_if_all_share"]
    assert 0 < values[20] <= values[10] <= values[5] <= values[1] <= 100
    rows = {(x["percent"], x["period_s"]): x for x in study["samples"]}
    assert rows[25, 5]["messages"] == stats["mobile"]["messages"]
    for row in rows.values():
        m = row["matching"]
        assert m["correct"] + m["wrong"] + m["abstained"] == row["messages"]
        assert row["matched_crossings"] <= row["covered"]
    assert rows[100, 5]["matched_crossings"] > 0
    assert rows[25, 5]["matching"]["abstained"] == stats["mobile"]["abstained"]
    for p in (0, 10, 25, 50, 100):
        assert rows[p, 5]["participants"] == rows[p, 10]["participants"]
        assert rows[p, 5]["covered"] >= rows[p, 10]["covered"]
    assert rows[0, 5]["covered"] == 0
    stats["loop_totals"] = {}
    (junction / "tempo.json").write_text(json.dumps(stats))
    with pytest.raises(RuntimeError, match="entry count"):
        evaluate(junction)


def test_same_traffic_paired_sampling_and_no_hidden_fields(junction):
    baseline = run(junction, save=True)
    schedule = (junction / "tempo.add.xml").read_bytes()

    def sample(percent, period):
        stats = run(junction, save=True, mobile=MobileConfig(percent, period, 42))
        mobile = stats.pop("mobile")
        assert stats == baseline
        assert (junction / "tempo.add.xml").read_bytes() == schedule
        packets = [
            json.loads(line)
            for line in (junction / "mobile.jsonl").read_text().splitlines()
        ]
        assert len(packets) == mobile["messages"]
        matched = [
            json.loads(line)
            for line in (junction / "matches.jsonl").read_text().splitlines()
        ]
        assert len(matched) == len(packets)
        assert sum(r["match"] is not None for r in matched) == mobile["matched"]
        for packet, result in zip(packets, matched, strict=True):
            assert all(
                packet[key] == result[key]
                for key in ("trip_id", "sequence", "measured_s")
            )
            if result["match"]:
                assert set(result["match"]) == {
                    "edge",
                    "downstream",
                    "signal",
                    "remaining_m",
                    "confidence",
                }
        previous = {}
        for p in packets:
            assert set(p) == {
                "trip_id",
                "sequence",
                "measured_s",
                "received_s",
                "x_m",
                "y_m",
                "accuracy_m",
                "speed_mps",
                "bearing_deg",
            }
            assert p["measured_s"] == p["received_s"]
            assert p["accuracy_m"] == 0
            assert (p["bearing_deg"] is None) == (p["speed_mps"] < 0.1)
            key = p["trip_id"]
            if key in previous:
                assert p["sequence"] == previous[key]["sequence"] + 1
                assert p["measured_s"] == previous[key]["measured_s"] + period
            else:
                assert p["sequence"] == 1
            previous[key] = p
        assert len(previous) == mobile["senders"] <= mobile["participants"]
        return {(p["trip_id"], p["measured_s"]) for p in packets}

    fast = sample(100, 5)
    assert fast and sample(100, 10) < fast
    assert sample(10, 5) <= sample(25, 5) <= fast
    assert not sample(0, 5)


@pytest.mark.parametrize(
    "percent,period",
    [(-1, 5), (101, 5), (float("nan"), 10), (True, 5), (10, 0), (10, 7)],
)
def test_invalid_settings(percent, period):
    with pytest.raises(ValueError):
        MobileConfig(percent, period)
