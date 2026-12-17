"""Evaluate shortlist recall, top-three agreement and conditional ranking quality."""
import json
from statistics import mean

from draft_room.artifacts import save_json
from draft_room.backtests.context_report import compare, hit
from draft_room.backtests.outcome_ranking import per_series, summarize
from draft_room.paths import RUNTIME


def metrics(rows):
    records = [(meta, None) for meta, _ in rows]
    ranks = {key: [r[key] for _, r in rows] for key in rows[0][1]}
    out = {"mean_size": mean(meta["size"] for meta, _ in rows)}
    for name, values in ranks.items():
        # Keep winner/loser comparisons on a common 12-rank scale for every mode.
        stats = summarize(per_series(records, [v if v <= 12 else 0 for v in values]))
        out[name] = {**stats, "top1": values.count(1)/len(values),
                     "hits": sum(map(hit, values)), "recall": mean(int(v > 0) for v in values),
                     "hits_from_new": sum(hit(v) for v, base in zip(values, ranks["original"]) if not base)}
    pairs = [("stage1", "expanded"), ("stage1", "rerank12"), ("expanded", "optimized"),
             ("rerank12", "optimized"), ("stage1", "optimized"), ("hybrid", "optimized"),
             ("original", "optimized")]
    out["paired"] = {b+"-vs-"+a: compare(rows, ranks[a], ranks[b]) for a, b in pairs}
    return out


def main():
    data = json.loads((RUNTIME / "expanded-rows.json").read_text(encoding="utf-8"))
    rows = data["rows"]
    summary = data["summary"]
    out = {k: summary[k] for k in ("cutoff", "series", "decisions")}
    out["ranking"] = {}
    series = sorted({m["series"] for m, _ in rows})
    thirds = {s: i*3//len(series) for i,s in enumerate(series)}
    for label in ("ban", "pick", 1, 2, 3, 4, 13, 14, 15, 16):
        subset = [(m, r) for m, r in rows if label in (m["kind"], m["phase"],
                                                       m["slot"] if m["slot"] >= 13 else None)]
        stats = out["ranking"][str(label)] = metrics(subset)
        stats["chronological_thirds"] = []
        for n in range(3):
            sample = [r for m, r in subset if thirds[m["series"]] == n]
            stats["chronological_thirds"].append({"n": len(sample), **{
                key: sum(hit(r[key]) for r in sample) for key in sample[0]}})
        print(label, len(subset), [round(stats[k]["top3"]*100, 2) for k in subset[0][1]])
    save_json(RUNTIME / "expanded-backtest.json", out, indent=2)


if __name__ == "__main__":
    main()
