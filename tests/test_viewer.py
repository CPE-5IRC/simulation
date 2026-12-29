import base64
import gzip

import numpy as np
import pytest
from helpers import make

from tempo_sim.network.model import LANE_WIDTH
from tempo_sim.viewer import Recorder, scene, write


def test_a_recording_gives_back_the_state_of_the_city():
    sim = make(1, 2, vehicles=600, walkers=200)
    recorder, seen = Recorder(sim, "a"), []
    for _ in range(60):
        sim.advance(None, 2.0)
        recorder.capture()
        seen.append(sim.snapshot())
    pack = recorder.pack()

    def read(name, kind):
        return np.frombuffer(gzip.decompress(base64.b64decode(pack["data"][name])), kind)

    assert pack["vehicles"] == [len(s["uid"]) for s in seen]
    assert (read("uid", "<u4") == np.concatenate([s["uid"] for s in seen])).all()
    assert read("position", "<u2") / 10 == pytest.approx(np.concatenate([s["pos"] for s in seen]), abs=0.051)
    assert pack["walkers"] == [len(s["crosswalk"]) for s in seen] and sum(pack["walkers"]) > 0
    assert read("stats", "<f4").reshape(-1, 4)[:, 0].tolist() == [2.0 * (k + 1) for k in range(60)]


def test_the_scene_follows_the_order_of_the_simulation(tmp_path):
    sim = make(1, 2)
    net, drawn = sim.network, scene(sim.compiled)
    assert len(drawn["elements"]) == len(sim.compiled.tables["el_len"])
    assert [e["length"] for e in drawn["elements"]] == pytest.approx(sim.compiled.tables["el_len"].tolist())
    right, left = (np.array(drawn["elements"][lane]["shape"]) for lane in (0, 1))
    assert np.linalg.norm(right - left, axis=1) == pytest.approx(LANE_WIDTH, abs=0.11)
    assert max(light["group"] for light in drawn["lights"]) < sum(map(len, sim.compiled.group_ids))
    assert len(drawn["crosswalks"]) == len(net.crosswalks)
    recorder = Recorder(sim, "a")
    recorder.capture()
    write(tmp_path / "replay.html", [recorder], "</script>")
    page = (tmp_path / "replay.html").read_text()
    assert "{{" not in page and page.count("</script>") == 2
