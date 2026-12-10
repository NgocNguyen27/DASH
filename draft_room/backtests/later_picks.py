"""Select the later-pick denial weight on validation series and test it on the chronological holdout."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from functools import cache, partial
from pathlib import Path

from draft_room.analysis.coach import (legal_choices, project_option, projected_factors, rank_recommendations,
                                       recommendation_candidates, recommendation_priority)
from draft_room.analysis.fearless_strategy import future_games
from draft_room.analysis.later_picks import later_pick_effects, later_pick_points
from draft_room.analysis.match_model import grid_matchup
from draft_room.analysis.ranking_policy import (RANK_FILE, SHORTLIST_SIZE, load_ranking, projections_affect_rank,
                                                rank_key)
from draft_room.artifacts import save_json
from draft_room.backtests import tune_ranking
from draft_room.backtests.archive import archive
from draft_room.backtests.draft_strategy import role_snapshot
from draft_room.backtests.recommendations import prepare
from draft_room.backtests.tune_ranking import final_model, initialize, measures
from draft_room.domain.champions import Catalog
from draft_room.domain.state import schedule
from draft_room.grid.evaluate import observations, paired_interval, read_results
from draft_room.paths import GRID_DB, RUNTIME

VARIANTS = ("deny", "net")
WEIGHTS = (0.0, .1, .2, .3, .5, .75, 1.0, 1.5, 2.0, 3.0)
FIELDS = ("id", "score", "scoutingPoints", "stagePoints", "duoPoints", "strategyPoints", "primaryFit")


def pick_slots(candidate_games, rng):
    for game, board, prior in candidate_games:
        for slot, move in enumerate(board[3]):
            if move["kind"] == "pick":
                yield game, board, prior, slot


def build_job(index, state, actual, kind, home, enemy, scouting, model, catalog, *, policies, role_data):
    if actual not in {row["id"] for row in legal_choices(state, catalog)}:
        return None
    config = state["config"]
    order = schedule(config["first"])
    slot = len(state["actions"])
    role_context = {**role_data, "lane": scouting.data["lane"]}
    slate = recommendation_candidates(state, state, catalog, home, enemy, order, slot, grid_matchup(model, config),
                                      scouting, policies, role_context, role_patch=state.get("historicalPatch"))
    rows = slate.rows[:SHORTLIST_SIZE]
    # The live scouting snapshot keeps growing, so evaluate the evidence now.
    values = {row["id"]: {variant: later_pick_points(later_pick_effects(
        row, slate.chances, scouting, catalog, "", net=variant == "net")) for variant in VARIANTS} for row in rows}
    compact = [{**{key: row[key] for key in FIELDS}, "laterPoints": 0.0} for row in rows]
    slate = replace(slate, rows=compact, flexes=[], policy={**slate.policy, "later": 0.0})
    return index, state, actual, home, enemy, model, slate, values, order[slot]["phase"]


def score_job(job):
    index, state, actual, home, enemy, model, slate, values, phase = job
    catalog = tune_ranking.CATALOG
    future = future_games(state)
    if projections_affect_rank(slate.policy, future[1]):
        matchup = grid_matchup(model, state["config"])
        baseline = projected_factors(state, catalog, home, enemy, matchup)
        project = cache(lambda cid: project_option(state, cid, catalog, home, enemy, matchup, baseline, future))
    else:
        def project(_cid):
            return None, None, [], []
    options, _ = rank_recommendations(slate, catalog, project)
    ranks = {}
    for variant in VARIANTS:
        for weight in WEIGHTS:
            ordered = sorted(options, key=lambda row: rank_key(
                row["draftDelta"], round(row["rankScore"] + weight * values[row["id"]][variant], 3),
                recommendation_priority(row), catalog.name(row["id"])))
            ranks[variant, weight] = next((i for i, row in enumerate(ordered, 1) if row["id"] == actual), 0)
    active = {variant: any(values[row["id"]][variant] for row in options) for variant in VARIANTS}
    return index, phase, ranks, active


def top3_rr(ranks):
    return sum(1 / rank for rank in ranks if 0 < rank <= 3) / len(ranks)


def select(rows, variant):
    def objective(weight):
        ranks = [row[2][variant, weight] for row in rows]
        return measures(ranks)["top3"], top3_rr(ranks), -weight
    return max(WEIGHTS, key=objective)


def compare(rows, before, after):
    if not rows:
        return {"decisions": 0}
    series = [row[0] for row in rows]
    old, new = ([row[2][key] for row in rows] for key in (before, after))
    hits = [[int(0 < rank <= 3) for rank in ranks] for ranks in (old, new)]
    base, tested = measures(old), measures(new)
    return {"decisions": len(rows), "series": len(set(series)), "baseline": base, "candidate": tested,
            "top3_delta": tested["top3"] - base["top3"], "top1_delta": tested["top1"] - base["top1"],
            "top3_ci95": paired_interval(series, [1] * len(rows), *hits),
            "changed": sum(a != b for a, b in zip(old, new))}


def summarize(rows, holdout):
    validation = [row for row in rows if row[0] < holdout]
    test = [row for row in rows if row[0] >= holdout]
    result = {"validation_decisions": len(validation), "holdout_decisions": len(test), "variants": {}}
    for variant in VARIANTS:
        weight = select(validation, variant)
        grid = {str(w): {"validation": measures([row[2][variant, w] for row in validation]),
                         "holdout": measures([row[2][variant, w] for row in test])} for w in WEIGHTS}
        result["variants"][variant] = {
            "selected_weight": weight, "grid": grid,
            "validation": compare(validation, (variant, 0.0), (variant, weight)),
            "holdout": compare(test, (variant, 0.0), (variant, weight)),
            "holdout_active": compare([row for row in test if row[3][variant]], (variant, 0.0), (variant, weight)),
            "holdout_early": compare([row for row in test if row[1] == 2], (variant, 0.0), (variant, weight)),
            "holdout_late": compare([row for row in test if row[1] == 4], (variant, 0.0), (variant, weight)),
            "active_share": sum(row[3][variant] for row in test) / len(test) if test else 0.0,
        }
    return result


def print_comparison(label, result):
    if not result.get("decisions"):
        print(f"{label:<28} no decisions")
        return
    lo, hi = result["top3_ci95"]
    print(f"{label:<28} {result['decisions']:>5}  top 3 {result['baseline']['top3']:.2%} → "
          f"{result['candidate']['top3']:.2%} ({result['top3_delta']:+.2%}, 95% CI {lo:+.2%} to {hi:+.2%}), "
          f"top 1 {result['top1_delta']:+.2%}, {result['changed']} ranks changed", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("grid_root", type=Path)
    parser.add_argument("--workers", type=int, choices=range(1, 13), default=8)
    parser.add_argument("--max-series", type=int, default=0, help="Limit each period for a smoke run.")
    args = parser.parse_args()
    policies = load_ranking(RUNTIME / RANK_FILE, GRID_DB)
    if not policies:
        parser.error("The independently tuned ranking weights are required.")
    catalog = Catalog(RUNTIME / "champions.json")
    grouped = read_results(args.grid_root, GRID_DB, catalog)
    data = archive(args.grid_root, grouped, catalog)
    validation, holdout = (int(len(grouped) * fraction) for fraction in (.60, .75))
    cutoff = grouped[holdout][0].day
    roles = role_snapshot(args.grid_root, catalog, grouped[:holdout], cutoff)
    base, _ = observations(grouped, catalog)
    combined = final_model(base, (validation, holdout))
    job = partial(build_job, policies=policies, role_data=roles)
    jobs = []
    for start, stop in ((validation, holdout), (holdout, len(grouped))):
        stop = min(stop, start + args.max_series) if args.max_series else stop
        print(f"Preparing pick decisions for series {start}–{stop - 1}.", flush=True)
        _, built, _ = prepare(grouped, data, catalog, combined, start, stop=stop, include_outcomes=False,
                              include_duos=True, select_slots=pick_slots, build_job=job)
        jobs.extend(row for row in built if row is not None)
    print(f"Scoring {len(jobs)} pick decisions.", flush=True)
    with ProcessPoolExecutor(max_workers=args.workers, initializer=initialize) as pool:
        rows = list(pool.map(score_job, jobs, chunksize=8))
    result = summarize(rows, holdout)
    result.update(cutoff=cutoff, weights=WEIGHTS)
    path = RUNTIME / ("later-pick-backtest-smoke.json" if args.max_series else "later-pick-backtest.json")
    save_json(path, result)
    print(f"Validation {result['validation_decisions']} decisions, holdout {result['holdout_decisions']}.")
    for variant, row in result["variants"].items():
        print(f"\n{variant}: selected weight {row['selected_weight']} "
              f"(signal active in {row['active_share']:.0%} of holdout decisions)")
        for label in ("validation", "holdout", "holdout_active", "holdout_early", "holdout_late"):
            print_comparison(label, row[label])
    print(f"Saved {path}.")


if __name__ == "__main__":
    main()
