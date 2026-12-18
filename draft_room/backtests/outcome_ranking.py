"""Tune the final pick and ban rank for both pro agreement and game results on chronological GRID series.

Agreement asks whether the recorded action is among the top cards. The win test asks whether, between evenly
matched teams, the ranking rates the winner's recorded actions above the loser's. Weights are searched on the
earlier half of the validation series, checked on its later half, and compared with the live weights on the
final-quarter holdout.
"""

import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from functools import partial
from pathlib import Path
from random import Random

from draft_room.analysis.coach import (legal_choices, project_option, projected_factors, rank_recommendations,
                                       recommendation_candidates, recommendation_priority)
from draft_room.analysis.fearless_strategy import future_games
from draft_room.analysis.match_model import BASE_KEYS, grid_database_signature, grid_matchup, sigmoid
from draft_room.analysis.ranking_policy import (FINAL_FILE, FINAL_VERSION, RANK_FILE, SCOUT_CAP, SHORTLIST_SCALE,
                                                SHORTLIST_SIZE, final_weights, load_ranking)
from draft_room.analysis.recommend_evidence import CATEGORIES, evidence_points
from draft_room.artifacts import save_json
from draft_room.backtests import tune_ranking
from draft_room.backtests.archive import archive
from draft_room.backtests.draft_strategy import fold_inputs
from draft_room.backtests.recommendations import prepare
from draft_room.backtests.tune_ranking import initialize
from draft_room.domain.champions import Catalog
from draft_room.domain.state import schedule
from draft_room.grid.evaluate import observations, read_results
from draft_room.paths import GRID_DB, RUNTIME

FIELDS = ("id", "score", "scoutingPoints", "stagePoints", "duoPoints", "strategyPoints", "primaryFit", "laterPoints", "scoutingReasons")
PARAMS = ("draft", "fit", *CATEGORIES, "fearless", "stage", "duo", "strategy", "later")
OPTIONS = {"draft": (0.0, .25, .5, 1.0), "fearless": (0.0, .5, 1.0), "later": (0.0, .5, 1.0),
           **{key: (0.0, .5, 1.0, 1.5) for key in ("fit", *CATEGORIES, "stage", "duo", "strategy")}}
CLOSE = .1
LIVE = "Live weights"
OBJECTIVES = ("Agreement", "Wins", "Both")


def all_slots(candidate_games, rng):
    for game, board, prior in candidate_games:
        for slot in range(len(board[3])):
            yield game, board, prior, slot


def strength_chance(model, config):
    matchup = grid_matchup(model, config)
    if not matchup:
        return None
    return sigmoid(sum(model["combined"][key] * matchup.strength[key] for key in BASE_KEYS))


def build_job(index, state, actual, kind, home, enemy, scouting, model, catalog, *, policies, role_data, results):
    config = state["config"]
    chance = strength_chance(model, config)
    if chance is None or actual not in {row["id"] for row in legal_choices(state, catalog)}:
        return None
    order = schedule(config["first"])
    slot = len(state["actions"])
    role_context = {**role_data, "lane": scouting.data["lane"]}
    slate = recommendation_candidates(state, state, catalog, home, enemy, order, slot, grid_matchup(model, config),
                                      scouting, policies, role_context, role_patch=state.get("historicalPatch"))
    rows = slate.rows[:SHORTLIST_SIZE]
    features = []
    for row in rows:
        raw = dict.fromkeys(CATEGORIES, 0.0)
        for entry in row["scoutingReasons"]:
            if entry.get("category") in raw:
                raw[entry["category"]] += entry.get("rawPoints", entry["points"])
        features.append({"id": row["id"], "name": catalog.name(row["id"]), "priority": recommendation_priority(row),
                         "fit": row["score"] / SHORTLIST_SCALE, **raw, "stage": row["stagePoints"],
                         "duo": row["duoPoints"], "strategy": row["strategyPoints"],
                         "later": row.get("laterPoints", 0.0)})
    compact = [{key: row.get(key, 0.0) for key in FIELDS} for row in rows]
    side_a, winner_a = results[state["historicalGame"]]
    meta = {"series": index, "game": state["historicalGame"], "side": config["side"], "kind": kind,
            "phase": order[slot]["phase"], "actual": actual, "won": (config["side"] == side_a) == winner_a,
            "chance": chance, "policy": slate.policy}
    return meta, state, home, enemy, model, replace(slate, rows=compact, flexes=[]), features


def score_job(job):
    meta, state, home, enemy, model, slate, features = job
    catalog = tune_ranking.CATALOG
    matchup = grid_matchup(model, state["config"])
    future = future_games(state)
    baseline = projected_factors(state, catalog, home, enemy, matchup)
    projections = {}

    def project(cid):
        if cid not in projections:
            projections[cid] = project_option(state, cid, catalog, home, enemy, matchup, baseline, future)
        return projections[cid]

    options, _ = rank_recommendations(slate, catalog, project)
    meta["live_rank"] = next((i for i, row in enumerate(options, 1) if row["id"] == meta["actual"]), 0)
    for row in features:
        swing, _, _, fearless = project(row["id"])
        row["swing"], row["fearlessRaw"] = swing, evidence_points(fearless)
    return meta, features


def adopted(result):
    """Agreement weights searched on the earlier validation series. The later validation series, never searched,
    must show a top-3 gain without a close-game win loss, and the holdout must not show either loss."""
    tested, holdout = result["gate"]["Agreement"], result["holdout"]["Agreement"]
    if tested["weights"] == result["live"]:
        return None
    gate, test = tested["intervals"], holdout["intervals"]
    if (gate["top3"][0] > 0 and gate["close_win_gap"][1] >= 0
            and holdout["candidate"]["top3"] >= holdout["live"]["top3"] and test["close_win_gap"][1] >= 0):
        return tested["weights"]
    return None


def split_point(series):
    """First series of the later half of the validation window, so each series falls wholly on one side."""
    ordered = sorted(set(series))
    return ordered[len(ordered) // 2] if ordered else 0


def save_final(report, database, path=RUNTIME / FINAL_FILE):
    weights = {kind: chosen for kind, result in report["kinds"].items() if (chosen := adopted(result))}
    evidence = {part: {kind: report["kinds"][kind][part]["Agreement"] for kind in weights}
                for part in ("search", "gate", "holdout")}
    save_json(path, {"version": FINAL_VERSION, "database_sha256": grid_database_signature(database),
                     "weights": weights, "selection": "Agreement search on earlier validation series, agreement and "
                     "close-game check on later validation series, no top-3 or close-game loss on the holdout",
                     "validation": evidence["gate"], "search": evidence["search"], "holdout": evidence["holdout"]})
    return weights


def rank_of(record, weights):
    meta, features = record
    scored = []
    for row in features:
        scout = min(SCOUT_CAP, max(-SCOUT_CAP, sum(weights[key] * row[key] for key in CATEGORIES)))
        total = ((row["swing"] or 0.0) * weights["draft"] + row["fit"] * weights["fit"] + scout
                 + row["fearlessRaw"] * weights["fearless"] + row["stage"] * weights["stage"]
                 + row["duo"] * weights["duo"] + row["strategy"] * weights["strategy"]
                 + row["later"] * weights["later"])
        scored.append((row["swing"] is None, -round(total, 3), -row["priority"], row["name"], row["id"]))
    ordered = [entry[-1] for entry in sorted(scored)]
    return ordered.index(meta["actual"]) + 1 if meta["actual"] in ordered else 0


def percentile(rank):
    return (SHORTLIST_SIZE + 1 - rank) / SHORTLIST_SIZE if rank else 0.0


def per_series(records, ranks):
    """Per-series sums so every metric and its interval resample whole series."""
    agreement = defaultdict(lambda: [0.0, 0.0, 0])
    teams = defaultdict(lambda: [0.0, 0])
    closes = {}
    for (meta, _), rank in zip(records, ranks):
        closes[meta["series"], meta["game"]] = abs(meta["chance"] - .5) <= CLOSE
        row = agreement[meta["series"]]
        row[0] += 1 / rank if 0 < rank <= 3 else 0.0
        row[1] += 0 < rank <= 3
        row[2] += 1
        team = teams[meta["series"], meta["game"], meta["won"]]
        team[0] += percentile(rank)
        team[1] += 1
    gaps = defaultdict(lambda: [0.0, 0, 0.0, 0])
    games = {(series, game) for series, game, _ in teams}
    for series, game in games:
        winner, loser = teams.get((series, game, True)), teams.get((series, game, False))
        if not (winner and loser):
            continue
        gap = winner[0] / winner[1] - loser[0] / loser[1]
        close = closes[series, game]
        row = gaps[series]
        row[0] += gap
        row[1] += 1
        if close:
            row[2] += gap
            row[3] += 1
    return {series: (*agreement[series], *gaps[series]) for series in agreement}


def summarize(groups):
    rows = list(groups.values())
    decisions = sum(row[2] for row in rows) or 1
    games = sum(row[4] for row in rows) or 1
    close = sum(row[6] for row in rows) or 1
    return {"mrr_at_3": sum(row[0] for row in rows) / decisions, "top3": sum(row[1] for row in rows) / decisions,
            "win_gap": sum(row[3] for row in rows) / games, "close_win_gap": sum(row[5] for row in rows) / close,
            "decisions": int(decisions), "games": int(games), "close_games": int(close)}


def difference_interval(before, after, metric, draws=1000):
    series = sorted(before)
    rng = Random(23)
    samples = []
    for _ in range(draws):
        picked = rng.choices(series, k=len(series))
        samples.append(summarize({i: after[s] for i, s in enumerate(picked)})[metric]
                       - summarize({i: before[s] for i, s in enumerate(picked)})[metric])
    samples.sort()
    return [samples[int(.025 * draws)], samples[int(.975 * draws) - 1]]


def spread(records, weights, metric, draws=200):
    groups = per_series(records, [rank_of(record, weights) for record in records])
    series = sorted(groups)
    rng = Random(29)
    values = sorted(summarize({i: groups[s] for i, s in enumerate(rng.choices(series, k=len(series)))})[metric]
                    for _ in range(draws))
    mean = sum(values) / draws
    return (sum((value - mean) ** 2 for value in values) / (draws - 1)) ** .5 or 1.0


def search(records, start, objective, scales):
    def value(weights):
        stats = summarize(per_series(records, [rank_of(record, weights) for record in records]))
        if objective == "Agreement":
            return stats["mrr_at_3"]
        if objective == "Wins":
            return stats["close_win_gap"]
        return stats["mrr_at_3"] / scales["mrr_at_3"] + stats["close_win_gap"] / scales["close_win_gap"]

    best, best_value = dict(start), value(start)
    for _ in range(4):
        improved = False
        for key in PARAMS:
            for option in OPTIONS[key]:
                if option == best[key]:
                    continue
                trial = {**best, key: option}
                score = value(trial)
                if score > best_value + 1e-9:
                    best, best_value, improved = trial, score, True
        if not improved:
            break
    return best


def report(label, records, live, weights):
    before = per_series(records, [rank_of(record, live) for record in records])
    after = per_series(records, [rank_of(record, weights) for record in records])
    base, tested = summarize(before), summarize(after)
    result = {"live": base, "candidate": tested, "weights": weights,
              "intervals": {metric: difference_interval(before, after, metric)
                            for metric in ("top3", "mrr_at_3", "win_gap", "close_win_gap")}}
    lines = [f"{label}:"]
    for metric, name in (("top3", "Top 3"), ("mrr_at_3", "MRR@3"), ("win_gap", "Win gap, all"),
                         ("close_win_gap", "Win gap, close")):
        lo, hi = result["intervals"][metric]
        lines.append(f"  {name:<15} {base[metric]:+.4f} → {tested[metric]:+.4f} "
                     f"(change 95% CI {lo:+.4f} to {hi:+.4f})")
    print("\n".join(lines), flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("grid_root", type=Path)
    parser.add_argument("--workers", type=int, choices=range(1, 13), default=8)
    parser.add_argument("--max-series", type=int, default=0, help="Limit each period for a smoke run.")
    parser.add_argument("--save-weights", action="store_true",
                        help="Save agreement-tuned weights that pass the later-validation and holdout checks.")
    args = parser.parse_args()
    if args.save_weights and args.max_series:
        parser.error("--save-weights requires the full replay.")
    # Retune from the frozen shortlist policy, never from weights selected on the evaluation period.
    policies = load_ranking(RUNTIME / RANK_FILE, GRID_DB)
    if not policies:
        parser.error("The independently tuned ranking weights are required.")
    catalog = Catalog(RUNTIME / "champions.json")
    grouped = read_results(args.grid_root, GRID_DB, catalog)
    data = archive(args.grid_root, grouped, catalog)
    validation, holdout = (int(len(grouped) * fraction) for fraction in (.60, .75))
    cutoff = grouped[holdout][0].day
    base, _ = observations(grouped, catalog)
    results = {game.key: (game.side_a, bool(game.winner_a)) for series in grouped for game in series}
    jobs = []
    for start, stop in ((validation, holdout), (holdout, len(grouped))):
        roles, combined = fold_inputs(args.grid_root, catalog, grouped, base, start)
        builder = partial(build_job, policies=policies, role_data=roles, results=results)
        stop = min(stop, start + args.max_series) if args.max_series else stop
        print(f"Preparing decisions for series {start}–{stop - 1}.", flush=True)
        _, built, _ = prepare(grouped, data, catalog, combined, start, stop=stop, include_outcomes=False,
                              include_duos=True, select_slots=all_slots, build_job=builder)
        jobs.extend(job for job in built if job is not None)
    print(f"Projecting {len(jobs)} decisions.", flush=True)
    records = []
    with ProcessPoolExecutor(max_workers=args.workers, initializer=initialize) as pool:
        for record in pool.map(score_job, jobs, chunksize=4):
            records.append(record)
            if len(records) % 1000 == 0:
                print(f"Projected {len(records)}/{len(jobs)} decisions.", flush=True)
    # Search on the earlier validation series and gate adoption on the later ones, which the search never sees.
    gate = split_point(record[0]["series"] for record in records if record[0]["series"] < holdout)
    output = {"cutoff": cutoff, "gate_from_series": gate, "gate_cutoff": grouped[gate][0].day,
              "close_band": [.5 - CLOSE, .5 + CLOSE], "kinds": {}, "database_sha256": grid_database_signature(GRID_DB)}
    for kind in ("pick", "ban"):
        subset = [record for record in records if record[0]["kind"] == kind]
        tuning = [record for record in subset if record[0]["series"] < holdout]
        searched = [record for record in tuning if record[0]["series"] < gate]
        checked = [record for record in tuning if record[0]["series"] >= gate]
        test = [record for record in subset if record[0]["series"] >= holdout]
        live = final_weights(policies[kind])
        matches = sum(rank_of(record, live) == record[0]["live_rank"] for record in subset) / len(subset)
        print(f"\n{kind.title()}: {len(searched)} search, {len(checked)} gate and {len(test)} holdout decisions. "
              f"Offline live rank reproduces the app on {matches:.1%}.", flush=True)
        scales = {metric: spread(searched, live, metric) for metric in ("mrr_at_3", "close_win_gap")}
        result = {"validation_decisions": len(tuning), "search_decisions": len(searched),
                  "gate_decisions": len(checked), "holdout_decisions": len(test), "reproduced": matches,
                  "live": live, "search": {}, "gate": {}, "validation": {}, "holdout": {}}
        result["holdout"][LIVE] = summarize(per_series(test, [rank_of(record, live) for record in test]))
        for objective in OBJECTIVES:
            weights = search(searched, live, objective, scales)
            changed = {key: value for key, value in weights.items() if value != live[key]}
            print(f"Tuned for {objective.lower()} on earlier validation: {changed or 'no change'}", flush=True)
            for part, label, rows in (("search", "Search", searched), ("gate", "Gate", checked),
                                      ("validation", "Validation", tuning), ("holdout", "Holdout", test)):
                result[part][objective] = report(f"  {label}, {objective.lower()} weights", rows, live, weights)
        result["adopted"] = adopted(result) is not None
        print(f"Agreement weights {'pass' if result['adopted'] else 'fail'} the gate and holdout checks.", flush=True)
        output["kinds"][kind] = result
    path = RUNTIME / ("outcome-ranking-smoke.json" if args.max_series else "outcome-ranking-backtest.json")
    save_json(path, output)
    print(f"\nSaved {path}.")
    if args.save_weights:
        saved = save_final(output, GRID_DB)
        print(f"Saved final-rank weights for {', '.join(saved) or 'no action type'} to {RUNTIME / FINAL_FILE}. "
              "Restart Draft Room to load them.")


if __name__ == "__main__":
    main()
