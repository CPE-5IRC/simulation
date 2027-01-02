"""Generate a standalone map using only anonymous, per-edge aggregates."""

import json
from pathlib import Path

import numpy as np

from validation.validate_pressure import OUT, TOTAL, TRAIN, config, lag


def export():
    cases = []
    offset = 0
    with np.load(OUT / "predictions.npz") as p:
        demand, flow = p["demand"], p["flow"]
        trend = p["demand_change"]
    for i in range(TRAIN, TOTAL):
        shape = json.loads((OUT / f"{i}.json").read_text())
        for j in range(2):
            with np.load(OUT / f"{i}-{j}.npz") as d:
                x = d["x"]
                end = offset + len(x)
                ids = list(d["edges"])
                values = np.column_stack(
                    (
                        demand[offset:end],
                        d["demand"],
                        x[:, 31] + x[:, 32],
                        flow[offset:end],
                        d["flow"],
                        np.nan_to_num(x[:, 29], nan=-1) * 100,
                        x[:, 28],
                        np.nan_to_num(trend[offset:end], nan=-999),
                        np.nan_to_num(
                            d["demand"] - lag(d["demand"], 30, len(ids)), nan=-999
                        ),
                    )
                )
                cases.append(
                    {
                        "name": f"{i} · {config(i)['city']['topology']} · "
                        + ("cyclique" if j else "réactif"),
                        "ids": ids,
                        "lines": [shape[k] for k in ids],
                        "values": values.round(1).reshape(-1, len(ids), 9).tolist(),
                    }
                )
                offset = end
    assert offset == len(flow)
    template = Path(__file__).with_name("pressure_map.html").read_text(encoding="utf-8")
    (OUT / "carte.html").write_text(
        template.replace("/*DATA*/[]", json.dumps(cases, allow_nan=False)),
        encoding="utf-8",
    )


if __name__ == "__main__":
    export()
