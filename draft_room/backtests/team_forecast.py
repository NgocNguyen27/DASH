"""Compare the league-first and team-first draft forecasts on chronological GRID replays.

For every saved decision, rebuild the forecast and the live rerank under both forecasts and under two sets of
phase weights: the earlier ones, tuned to agree with recorded drafts, and plain 1x weights. Each decision only
sees series that finished earlier. Reports:

- forecast agreement: is the acting team's recorded move the forecast's first, or in its top three;
- ranking agreement and the wins test from outcome_ranking: between evenly matched teams, does the ranking
  rate the winner's recorded moves above the loser's;
- the same agreement for teams with at least ten recorded drafts, where team habits can speak.

Results (2026-12-21), "team/plain" (live) against "league/agreement" (before), 95% series-bootstrap intervals:
- validation, 6,180 decisions: ranking top-3 -2.1 points [-3.0, -1.2]; wins gap neutral [-0.010, +0.008];
  ban forecast top-3 43.7% against 42.4%;
- holdout, 8,420 decisions: ranking top-3 -2.2 points [-3.0, -1.5]; wins gap +0.010 [+0.001, +0.018];
  ban forecast top-3 37.1% against 36.4%.
Replacing league counts with team habits, or weighting all 40 drafts equally, predicted teams' own moves worse;
half-strength forecast weights cost eight points of agreement and were worse on the validation wins test; bans
forecast from the other team's picks alone were worse on the validation wins test.

Run on the validation window first, then the holdout:
    python -m draft_room.backtests.team_forecast <grid_root> --validation
    python -m draft_room.backtests.team_forecast <grid_root>
"""
import sys
from collections import defaultdict

from draft_room.analysis.phase_weights import AGREEMENT_WEIGHTS, PHASE_WEIGHTS, adjustment
from draft_room.analysis.responses import HABIT_SHRINK
from draft_room.analysis.rotation import rotation_lines
from draft_room.analysis.shortlist import DEPTH, context_bonus
from draft_room.artifacts import save_json
from draft_room.backtests.outcome_ranking import difference_interval, per_series, summarize
from draft_room.backtests.responses import replay
from draft_room.domain.champions import Catalog
from draft_room.domain.state import other
from draft_room.paths import RUNTIME

# "league" is the forecast before team habits; "team" adds each team's recent habits (the live default).
FORECASTS = {"league": {"teamFirst": False}, "team": {}, "own-bans": {"banHabit": "own"},
             "threat-bans": {"banHabit": "threat"}}
WEIGHTS = {"agreement": AGREEMENT_WEIGHTS, "plain": PHASE_WEIGHTS,
           # No forecast and no demand: only the simulated continuation stays.
           "nohistory": {phase: (0., 0., weights[2]) for phase, weights in PHASE_WEIGHTS.items()}}
# The ranking before this change: league-only forecast with the agreement-tuned weights.
BASELINE = "league/agreement"
SEASONED = 10


def evaluate(job):
    rows, data, roles = job
    catalog = Catalog(RUNTIME / "champions.json")
    results = []
    for meta, state, home, enemy, options in rows:
        side = state["config"]["side"]
        actual = meta["actual"]
        ids = [row["id"] for row in options]
        habits = (data.get("habits") or {}).get(state["config"]["team"].casefold()) or {}
        record = {"meta": meta, "drafts": habits.get("drafts", 0), "forecast": {}, "rank": {}}
        for name, flags in FORECASTS.items():
            model = {**data, "contextual": True, **flags}
            forecast = []
            # The live shortlist forecasts the acting team from the other side's pool view.
            rotation_lines(state, catalog, home, enemy, roles, [], responses={**model, "poolSide": other(side)},
                           forecast=forecast, forecast_limit=DEPTH)
            record["forecast"][name] = forecast.index(actual) + 1 if actual in forecast else 0
            ranks = {cid: i for i, cid in enumerate(forecast, 1)}
            lines = rotation_lines(state, catalog, home, enemy, roles, ids, responses={**model, "poolSide": side})
            for label, weights in WEIGHTS.items():
                phase = weights[meta["phase"]]

                def score(row):
                    line = lines.get(row["id"])
                    if not line:
                        return -row["rankScore"]
                    demand = line.get("demand", 0.)
                    future = round(line.get("points", 0.) - demand, 3)
                    return -round(row["rankScore"] + adjustment(context_bonus(ranks.get(row["id"])), demand, future,
                                                                phase), 3)
                ordered = [row["id"] for row in sorted(options, key=score)]
                record["rank"][f"{name}/{label}"] = ordered.index(actual) + 1 if actual in ordered else 0
        # The replay harness reads the decision's meta from the first field.
        results.append((meta, record))
    return results


def agreement(ranks):
    n = len(ranks) or 1
    return {"top1": sum(r == 1 for r in ranks) / n, "top3": sum(0 < r <= 3 for r in ranks) / n, "decisions": len(ranks)}


def main():
    validation = "--validation" in sys.argv
    if validation:
        sys.argv.remove("--validation")
    pairs, output, smoke = replay(evaluate, expanded=True, validation=validation)
    results = [record for _, record in pairs]
    records = [(r["meta"], None) for r in results]
    report = {"window": "validation" if validation else "holdout", "habitShrink": HABIT_SHRINK, **output,
              "forecast": {}, "ranking": {}, "seasoned": {}, "delta95": {}}
    for name in FORECASTS:
        report["forecast"][name] = agreement([r["forecast"][name] for r in results])
        report["seasoned"]["forecast " + name] = agreement(
            [r["forecast"][name] for r in results if r["drafts"] >= SEASONED])
    groups = {}
    for label in results[0]["rank"]:
        ranks = [r["rank"][label] for r in results]
        groups[label] = per_series(records, ranks)
        report["ranking"][label] = {**summarize(groups[label]), "top1": sum(r == 1 for r in ranks) / len(ranks)}
        report["seasoned"]["ranking " + label] = agreement(
            [r["rank"][label] for r in results if r["drafts"] >= SEASONED])
    for label, group in groups.items():
        if label != BASELINE:
            report["delta95"][label] = {metric: difference_interval(groups[BASELINE], group, metric)
                                        for metric in ("top3", "mrr_at_3", "win_gap", "close_win_gap")}
    by_kind = defaultdict(dict)
    for kind in ("ban", "pick"):
        subset = [r for r in results if r["meta"]["kind"] == kind]
        for name in FORECASTS:
            by_kind[kind]["forecast " + name] = agreement([r["forecast"][name] for r in subset])
        for label in results[0]["rank"]:
            by_kind[kind]["ranking " + label] = agreement([r["rank"][label] for r in subset])
    report["byKind"] = by_kind
    name = f"team-forecast-{report['window']}{'-smoke' if smoke else ''}.json"
    save_json(RUNTIME / name, report, indent=2)
    print(f"Saved {RUNTIME / name}")
    for section in ("forecast", "ranking", "seasoned"):
        print(section)
        for label, stats in report[section].items():
            print("  ", label, {k: round(v, 4) if isinstance(v, float) else v for k, v in stats.items()})
    print("delta95 vs", BASELINE)
    for label, stats in report["delta95"].items():
        print("  ", label, {k: [round(x, 4) for x in v] for k, v in stats.items()})


if __name__ == "__main__":
    main()
