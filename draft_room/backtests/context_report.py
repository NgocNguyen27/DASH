"""Summarize saved paired context replays without rerunning the search."""
import json
from collections import defaultdict
from random import Random
from statistics import mean

from draft_room.artifacts import save_json
from draft_room.backtests.outcome_ranking import per_series, summarize
from draft_room.paths import RUNTIME


def hit(rank):
    return int(0 < rank <= 3)


def compare(rows, before, after):
    pairs = defaultdict(list)
    for r, a, b in zip(rows, before, after):
        pairs[r[0]["series"]].append(hit(b) - hit(a))
    blocks = [(sum(v), len(v)) for v in pairs.values()]
    rng = Random(23)
    samples = []
    for _ in range(2000):
        totals, counts = zip(*rng.choices(blocks, k=len(blocks)))
        samples.append(sum(totals) / sum(counts))
    samples.sort()
    diffs = [d for values in pairs.values() for d in values]
    return {"delta": mean(diffs), "ci95": [samples[50], samples[1949]],
            "gained": diffs.count(1), "lost": diffs.count(-1)}


def calibration(diag):
    bins = defaultdict(list)
    for _, p, hit1 in diag:
        bins[int(p * 10)].append(p-hit1)
    return {"logloss": mean(d[0] for d in diag),
            "ece": sum(abs(sum(v)) for v in bins.values()) / len(diag)}


def metrics(rows, index):
    ranks = {key: [r[index][key] for r in rows] for key in rows[0][index]}
    result = {}
    for key, values in ranks.items():
        stats = summarize(per_series([(r[0], None) for r in rows], values))
        if index == 2:
            stats = {k: stats[k] for k in ("top3", "mrr_at_3", "decisions")}
            if key != "frequency":
                stats.update(calibration([r[4][key] for r in rows]))
        result[key] = dict(stats, top1=values.count(1)/len(rows))
    pairs = [("hybrid", "context")]
    if index == 1:
        pairs.extend([("hybrid", "combined"), ("original", "combined"), ("context", "combined")])
        result["shortlist"] = {"recall12": mean(int(v > 0) for v in ranks["original"]),
                               "extended20": mean(int(r[0]["extended"] > 0) for r in rows)}
        result["adjusted"] = sum(r[5] > 0 for r in rows)
    else:
        pairs.append(("frequency", "context"))
    result["paired"] = {b+"-vs-"+a: compare(rows, ranks[a], ranks[b]) for a, b in pairs}
    return result


def main():
    data = json.loads((RUNTIME / "context-rows.json").read_text(encoding="utf-8"))
    output, rows = data["summary"], data["rows"]
    for label in ("ban", "pick", 1, 2, 3, 4, *range(13, 17)):
        subset = [r for r in rows if label in (r[0]["kind"], r[0]["phase"], r[0]["slot"] if r[0]["slot"] >= 13 else None)]
        if not subset:
            continue
        group = str(label)
        rankings = output["ranking"][group] = metrics(subset, 1)
        output["forecast"][group] = metrics(subset, 2)
        replies = [r for r in subset if r[3]]
        if replies:
            output["replies"][group] = metrics(replies, 2)
        print(label, len(subset), [round(rankings[k]["top3"]*100, 2)
                                  for k in ("original", "hybrid", "context", "combined")])
    series = sorted({r[0]["series"] for r in rows})
    block = {s: 3*i//len(series) for i, s in enumerate(series)}
    output["chronological_thirds"] = []
    for n in range(3):
        sample = [r for r in rows if block[r[0]["series"]] == n]
        counts = {}
        for key in ("ban", "pick", 3):
            subset = [r for r in sample if key in (r[0]["kind"], r[0]["phase"])]
            counts[str(key)] = {"n": len(subset), **{mode: sum(hit(r[1][mode]) for r in subset)
                                                   for mode in subset[0][1]}}
        output["chronological_thirds"].append(counts)
    save_json(RUNTIME / "context-backtest.json", output, indent=2)


if __name__ == "__main__":
    main()
