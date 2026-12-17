"""Paired replay of production ranking and candidate-dependent rotation search."""
import argparse
from concurrent.futures import ProcessPoolExecutor
from functools import partial
from pathlib import Path

from draft_room.analysis.coach import (legal_choices, projected_factors, project_option,
                                       rank_recommendations, recommendation_candidates)
from draft_room.analysis.fearless_strategy import future_games
from draft_room.analysis.match_model import grid_matchup
from draft_room.analysis.ranking_policy import (FINAL_FILE, RANK_FILE, load_final_ranking, load_ranking,
                                                projections_affect_rank, with_final)
from draft_room.analysis.shortlist import contextual_roots
from draft_room.analysis.ranking_policy import SHORTLIST_SIZE
from draft_room.artifacts import save_json
from draft_room.backtests.responses import align_prior_sides, snapshots
from draft_room.backtests.archive import archive
from draft_room.backtests.draft_strategy import fold_inputs
from draft_room.backtests.outcome_ranking import all_slots, strength_chance
from draft_room.backtests.recommendations import prepare
from draft_room.domain.champions import Catalog
from draft_room.domain.state import schedule
from draft_room.grid.evaluate import observations, read_results
from draft_room.paths import GRID_DB, RUNTIME


def decision(index, state, actual, kind, home, enemy, scouting, model, catalog, *, policies, roles, results, contexts=None):
    config = state["config"]
    chance = strength_chance(model, config)
    if chance is None or actual not in {row["id"] for row in legal_choices(state, catalog)}:
        return None
    order = schedule(config["first"])
    slot = len(state["actions"])
    matchup = grid_matchup(model, config)
    slate = recommendation_candidates(state, state, catalog, home, enemy, order, slot, matchup,
                                      scouting, policies, {**roles, "lane": scouting.data["lane"]},
                                      role_patch=state["historicalPatch"])
    future = future_games(state)
    if projections_affect_rank(slate.policy, future[1]):
        cache = {} if contexts is not None else None
        baseline = projected_factors(state, catalog, home, enemy, matchup, cache)
        def project(cid):
            return project_option(state, cid, catalog, home, enemy, matchup, baseline, future, cache)
    else:
        def project(cid):
            return None, None, [], []
    slate.flexes = []
    if contexts is not None:
        model, series = contexts[index]
        align_prior_sides(state, series)
        slate.rows = contextual_roots(slate.rows, SHORTLIST_SIZE, state, catalog, home, enemy, roles, model)
    options, _ = rank_recommendations(slate, catalog, project,
                                      shortlist_size=len(slate.rows) if contexts is not None else SHORTLIST_SIZE)
    side, won = results[state["historicalGame"]]
    meta = dict(series=index, game=state["historicalGame"], phase=order[slot]["phase"], kind=kind,
                actual=actual, chance=chance, won=(side == config["side"]) == won)
    keys = ("id", "rankScore", "contextRank", "contextAdded") if contexts is not None else ("id", "rankScore")
    return meta, state, home, enemy, [{k: r[k] for k in keys} for r in options]


def chunk(args):
    start, stop, grouped, data, combined, roles, policies, results, contexts = args
    catalog = Catalog(RUNTIME / "champions.json")
    builder = partial(decision, roles=roles, policies=policies, results=results, contexts=contexts)
    _, rows, _ = prepare(grouped, data, catalog, combined, start, stop=stop, include_outcomes=False,
                         include_duos=True, select_slots=all_slots, build_job=builder)
    if contexts is not None:
        save_json(RUNTIME / f"expanded-part-{start}-{stop}.json", [r for r in rows if r])
    print(f"Completed series {start}–{stop-1}", flush=True)
    return [r for r in rows if r]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("grid_root", type=Path)
    parser.add_argument("--workers", type=int, choices=range(1, 13), default=6)
    parser.add_argument("--max-series", type=int, default=0)
    parser.add_argument("--expanded", action="store_true", help="Build contextual prefixes for expanded replay")
    parser.add_argument("--validation", action="store_true", help="Prepare the earlier phase-weight selection window")
    args = parser.parse_args()
    if args.validation:
        if args.max_series:
            parser.error("Validation requires the complete earlier window")
        args.expanded = True
    policies = with_final(load_ranking(RUNTIME / RANK_FILE, GRID_DB), load_final_ranking(RUNTIME / FINAL_FILE, GRID_DB))
    if not policies:
        parser.error("Missing saved ranking policy")
    catalog = Catalog(RUNTIME / "champions.json")
    grouped = read_results(args.grid_root, GRID_DB, catalog)
    data = archive(args.grid_root, grouped, catalog)
    holdout = int(.75 * len(grouped))
    start = int(.60 * len(grouped)) if args.validation else holdout
    stop = min(len(grouped), start + args.max_series) if args.max_series else len(grouped)
    if args.validation:
        stop = holdout
    base, _ = observations(grouped, catalog)
    print("Freezing at", grouped[start][0].day, flush=True)
    roles, combined = fold_inputs(args.grid_root, catalog, grouped, base, start)
    results = {g.key: (g.side_a, bool(g.winner_a)) for group in grouped for g in group}
    contexts = {}
    if args.expanded:
        markers = [[{"series": i}] for i in range(start, stop)]
        for batch, snapshot in snapshots(grouped, data["drafts"], markers):
            i = batch[0][0]["series"]
            contexts[i] = ({**snapshot, "contextual": True}, grouped[i])
    jobs = [(i, min(i+8, stop), grouped, data, combined, roles, policies, results,
             {j: contexts[j] for j in range(i, min(i+8, stop))} if contexts else None)
            for i in range(start, stop, 8)]
    with ProcessPoolExecutor(args.workers) as pool:
        rows = [row for batch in pool.map(chunk, jobs) for row in batch]
    print("Prepared", len(rows), flush=True)
    if args.expanded:
        filename = "expanded-prefixes-smoke.json" if args.max_series else "expanded-prefixes.json"
        if args.validation:
            filename = "phase-validation-prefixes.json"
            cutoff = grouped[holdout][0].day
            rows = [r for r in rows if max(g.day for g in grouped[r[0]["series"]]) < cutoff]
        save_json(RUNTIME / filename, {"rows": rows, "roles": roles})
        return
    if not args.max_series:
        save_json(RUNTIME / "rotation-prefixes.json", {"rows": rows, "roles": roles})
    from draft_room.backtests.rotation_eval import evaluate
    evaluate(rows, roles, catalog, args.workers, bool(args.max_series))


if __name__ == "__main__":
    main()
