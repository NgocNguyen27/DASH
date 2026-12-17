"""Paired single-signal and joint ranking replay with previous ranking controls."""
import json
from collections import Counter

from draft_room.analysis.phase_weights import PHASE_WEIGHTS, adjustment
from draft_room.analysis.strategic import LAYERS, strategy_points
from draft_room.artifacts import save_json
from draft_room.backtests.context_report import compare, hit
from draft_room.backtests.outcome_ranking import per_series, summarize
from draft_room.backtests.phase_report import evaluate
from draft_room.paths import RUNTIME


def decisions(features, previous):
    for (meta, _, options, details), (_, ranks, _, _) in zip(features, previous):
        current = {}
        for mode in (*LAYERS, "all"):
            def score(row):
                cid, base, forecast, demand, future = row[:5]
                points = adjustment(forecast, demand, future, PHASE_WEIGHTS[meta["phase"]])
                points = round(points + strategy_points(details.get(cid, {}), mode), 3)
                return -round(base + points, 3)
            ordered = sorted(options, key=score)
            current[mode] = next((i for i,r in enumerate(ordered,1) if r[0] == meta["actual"]), 0)
        active = sorted({k for signals in details.values() for k,v in signals.items() if v["points"]})
        yield meta, {**ranks, **current}, active


def metrics(rows):
    records = [(meta, None) for meta, *_ in rows]
    ranks = {key: [r[1][key] for r in rows] for key in rows[0][1]}
    out = {"active": dict(Counter(k for _,_,keys in rows for k in keys))}
    for key, values in ranks.items():
        stats = summarize(per_series(records, [v if v <= 12 else 0 for v in values]))
        out[key] = dict(stats, top1=values.count(1)/len(values), hits=sum(map(hit, values)))
    out["paired"] = {k: compare(rows, ranks["phase"], ranks[k]) for k in (*LAYERS, "all")}
    return out


def main():
    data = json.loads((RUNTIME / "strategy-layers-features.json").read_text(encoding="utf-8"))
    previous = evaluate([r[:3] for r in data["rows"]])
    rows = list(decisions(data["rows"], previous))
    out = {k: data["summary"][k] for k in ("cutoff", "series", "decisions")}
    out["ranking"] = {}
    out["exploration"] = {}
    for window in ("adjacent", "separated", "all"):
        sample = [r for r in previous if r[2] and (r[2] == window or window == "all")]
        group = out["exploration"][window] = {"n": len(sample)}
        for metric in ("ordered", "unordered"):
            counts = {k: [r[3][k][metric] for r in sample] for k in ("phase", "exploration", "combined")}
            group[metric] = {k: sum(v) for k,v in counts.items()}
            group[metric]["paired"] = compare(sample, counts["phase"], counts["exploration"])
    for key in ("ban","pick",1,2,3,4,13,14,15,16):
        subset = [r for r in rows if key in (r[0]["kind"], r[0]["phase"],
                                             r[0]["slot"] if r[0]["slot"] >= 13 else None)]
        report = out["ranking"][str(key)] = metrics(subset)
        print(key, [round(100*report[k]["top3"], 2) for k in subset[0][1]], flush=True)
    out["eligible"] = {}
    for k in LAYERS:
        subset = [r for r in rows if k in r[2]]
        if subset:
            out["eligible"][k] = metrics(subset)
    save_json(RUNTIME / "strategy-layers-rows.json", rows)
    save_json(RUNTIME / "strategy-layers-backtest.json", out, indent=2)


if __name__ == "__main__":
    main()
