"""Score phase and pick-package variants against identical historical prefixes."""
import json
from statistics import mean

from draft_room.analysis.phase_weights import PHASE_WEIGHTS, UNIT, order_options
from draft_room.artifacts import save_json
from draft_room.backtests.context_report import compare, hit
from draft_room.backtests.outcome_ranking import per_series, summarize
from draft_room.domain.state import schedule
from draft_room.paths import RUNTIME

MODES = ("expanded", "phase", "packages", "combined")
PAIRS = (("expanded", "phase"), ("expanded", "packages"), ("expanded", "combined"),
         ("phase", "combined"), ("stage1", "combined"), ("hybrid", "combined"), ("original", "combined"))


def evaluate(rows):
    recorded = {(m["game"], m["slot"]): m["actual"] for m, _, _ in rows}
    schedule_order = schedule("blue")  # Only equality of acting sides matters.
    decisions = []
    for meta, controls, candidates in rows:
        ranks = dict(controls)
        i = meta["slot"] - 1
        turn = schedule_order[i]
        partner = next((j for j in range(i+1, len(schedule_order))
                        if turn["kind"] == "pick" and schedule_order[j] == turn), None)
        second = recorded[meta["game"], partner+1] if partner is not None else None
        pairs = {}
        for mode in MODES:
            weights = PHASE_WEIGHTS[meta["phase"]] if mode in ("phase", "combined") else UNIT
            package = mode in ("packages", "combined")
            ordered = order_options(candidates, weights, package)
            ranks[mode] = next((n for n, r in enumerate(ordered, 1) if r[0] == meta["actual"]), 0)
            if second:
                # Look up the next recorded pick only for evaluation.
                suggested = [(r[0], r[7 if package else 6]) for r in ordered[:3]]
                target = (meta["actual"], second)
                pairs[mode] = {"ordered": int(target in suggested),
                               "unordered": int(target in suggested or target[::-1] in suggested)}
                if mode == "phase":
                    preview = [(r[0], r[7]) for r in ordered[:3]]
                    pairs["exploration"] = {"ordered": int(target in preview),
                                            "unordered": int(target in preview or target[::-1] in preview)}
        window = ("adjacent" if partner == i+1 else "separated") if second else None
        decisions.append((meta, ranks, window, pairs))
    return decisions


def metrics(rows):
    records = [(meta, None) for meta, *_ in rows]
    ranks = {k: [r[1][k] for r in rows] for k in rows[0][1]}
    out = {}
    for k, values in ranks.items():
        stats = summarize(per_series(records, [v if v <= 12 else 0 for v in values]))
        out[k] = dict(stats, top1=values.count(1)/len(values), hits=sum(map(hit, values)))
    out["paired"] = {b+"-vs-"+a: compare(rows, ranks[a], ranks[b]) for a,b in PAIRS}
    return out


def pair_metrics(rows, key):
    out = {}
    for metric in ("ordered", "unordered"):
        hits = {mode: [r[3][mode][metric] for r in rows] for mode in MODES}
        out[metric] = {mode: {"hits": sum(values), "rate": mean(values)} for mode, values in hits.items()}
        out[metric]["paired"] = {b+"-vs-"+a: compare(rows, hits[a], hits[b]) for a,b in PAIRS[:4]}
    out["n"] = len(rows)
    print(key, len(rows), [out["ordered"][k]["hits"] for k in MODES], flush=True)
    return out


def main():
    data = json.loads((RUNTIME / "phase-holdout-features.json").read_text(encoding="utf-8"))
    tuning = json.loads((RUNTIME / "phase-tuning.json").read_text(encoding="utf-8"))
    if any(list(w) != tuning["phases"][str(k)]["weights"] for k,w in PHASE_WEIGHTS.items()):
        raise ValueError("Frozen phase multipliers differ from validation")
    rows = evaluate(data["rows"])
    out = {k: data["summary"][k] for k in ("cutoff", "series", "decisions")}
    out.update(tuning=tuning, ranking={}, pairs={})
    for label in ("ban", "pick", 1, 2, 3, 4, 13, 14, 15, 16):
        subset = [r for r in rows if label in (r[0]["kind"], r[0]["phase"],
                                               r[0]["slot"] if r[0]["slot"] >= 13 else None)]
        result = out["ranking"][str(label)] = metrics(subset)
        print(label, [round(100*result[k]["top3"], 2) for k in subset[0][1]], flush=True)
    for key in ("adjacent", "separated", "all"):
        subset = [r for r in rows if r[2] and (r[2] == key or key == "all")]
        out["pairs"][key] = pair_metrics(subset, key)
    save_json(RUNTIME / "phase-package-rows.json", rows)
    save_json(RUNTIME / "phase-package-backtest.json", out, indent=2)


if __name__ == "__main__":
    main()
