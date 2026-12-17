"""Test whether later-pick denial predicts held-out winners, especially between evenly matched teams."""

import argparse
from collections import defaultdict
from pathlib import Path
from random import Random

from draft_room.analysis.coach import opponent_pick_chances
from draft_room.analysis.draft_strategy import RolePlans
from draft_room.analysis.later_picks import later_pick_effects, later_pick_points
from draft_room.analysis.match_model import BASE_KEYS, DRAFT_KEYS
from draft_room.analysis.recommend_evidence import Scouting
from draft_room.artifacts import save_json
from draft_room.backtests.archive import archive
from draft_room.backtests.recommendations import prepare, state_for
from draft_room.domain.champions import Catalog
from draft_room.domain.state import other
from draft_room.grid.evaluate import fit_validated, metrics, paired_interval, predict, read_results
from draft_room.paths import GRID_DB, RUNTIME

DENIAL = "Later pick denial"
NET = "Later pick net"
STRENGTH = "Strength only"
DRAFT = "Strength + draft"
MODELS = {STRENGTH: BASE_KEYS, DRAFT: BASE_KEYS + DRAFT_KEYS,
          "+ later denial": BASE_KEYS + DRAFT_KEYS + (DENIAL,), "+ later net": BASE_KEYS + DRAFT_KEYS + (NET,)}
CLOSE = {"Close (40–60%)": .1, "Very close (45–55%)": .05}


def later_values(game, board, prior, history, samples, *, catalog, roles):
    """Each team's summed denial value for the picks it actually made, using only earlier games."""
    _, _, _, actions = board
    totals = {variant: dict.fromkeys(samples, 0.0) for variant in (DENIAL, NET)}
    for slot, move in enumerate(actions):
        side, cid = move["side"], move["id"]
        if move["kind"] != "pick":
            continue
        state = state_for(game, board, prior, side)
        state["actions"] = actions[:slot]
        plans = RolePlans(catalog, roles, state["config"]["team"], game.patch)
        picks = [a["id"] for a in state["actions"] if a["kind"] == "pick" and a["side"] == side]
        lanes = next(iter(plans.plans((*picks, cid))), {})
        if not lanes.get(cid):
            continue
        home, enemy = samples[side]
        scouting = Scouting(history.scouting, state["config"], catalog)
        row = {"id": cid, "kind": "pick", "primaryLane": lanes[cid]}
        chances = opponent_pick_chances(state, catalog, home, enemy, slot)
        for variant in totals:
            effects = later_pick_effects(row, chances, scouting, catalog, "", net=variant == NET)
            totals[variant][side] += later_pick_points(effects)
    return {variant: values[game.side_a] - values[game.side_b] for variant, values in totals.items()}


def bootstrap_share(series_ids, hits):
    groups = defaultdict(lambda: [0, 0])
    for series, hit in zip(series_ids, hits):
        groups[series][0] += hit
        groups[series][1] += 1
    rows = list(groups.values())
    rng = Random(23)
    samples = sorted(sum(a for a, _ in pick) / sum(n for _, n in pick)
                     for pick in (rng.choices(rows, k=len(rows)) for _ in range(1000)))
    return [samples[25], samples[974]]


def evaluate(rows, models):
    ids = [index for index, _, _ in rows]
    outcomes = [y for _, _, y in rows]
    probabilities = {name: predict([(row, y) for _, row, y in rows], model) for name, model in models.items()}
    result = {"games": len(rows), "series": len(set(ids)),
              "metrics": {name: metrics(probs, outcomes) for name, probs in probabilities.items()}}
    # Positive intervals mean the later model has the lower Brier score.
    result["brier_gain_ci"] = {
        "draft_over_strength": paired_interval(ids, outcomes, probabilities[STRENGTH], probabilities[DRAFT]),
        **{name: paired_interval(ids, outcomes, probabilities[DRAFT], probabilities[name])
           for name in models if name.startswith("+")}}
    for variant in (DENIAL, NET):
        decided = [(index, int((row[variant] > 0) == bool(y))) for index, row, y in rows if row[variant]]
        result[f"{variant} decided"] = {
            "games": len(decided),
            "higher_value_won": sum(hit for _, hit in decided) / len(decided) if decided else None,
            "ci95": bootstrap_share(*zip(*decided)) if decided else None}
    return result


def print_result(label, result):
    print(f"\n{label}: {result['games']} games across {result['series']} series")
    for name, row in result["metrics"].items():
        print(f"  {name:<18} Brier {row['brier']:.5f}  log loss {row['log_loss']:.5f}  accuracy {row['accuracy']:.1%}")
    for name, (lo, hi) in result["brier_gain_ci"].items():
        print(f"  Brier gain {name:<20} 95% CI [{lo:+.5f}, {hi:+.5f}]")
    for variant in (DENIAL, NET):
        row = result[f"{variant} decided"]
        if row["games"]:
            lo, hi = row["ci95"]
            print(f"  {variant}: higher-value team won {row['higher_value_won']:.1%} of {row['games']} games "
                  f"(95% CI {lo:.1%} to {hi:.1%})")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("grid_root", type=Path)
    parser.add_argument("--max-series", type=int, default=0, help="Stop after this many series for a smoke run.")
    args = parser.parse_args()
    catalog = Catalog(RUNTIME / "champions.json")
    grouped = read_results(args.grid_root, GRID_DB, catalog)
    data = archive(args.grid_root, grouped, catalog)
    stop = min(len(grouped), args.max_series) if args.max_series else len(grouped)
    train_end, test_start = (int(stop * fraction) for fraction in (.60, .75))
    cutoff = grouped[test_start][0].day

    def extra(game, board, prior, history, samples):
        return later_values(game, board, prior, history, samples, catalog=catalog,
                            roles={"archive": history.role_counts})

    print(f"Building past-only winner features for {stop} series.", flush=True)
    examples, _, _ = prepare(grouped, data, catalog, {}, stop, stop=stop, include_outcomes=True,
                             select_slots=lambda *_: (), outcome_extra=extra)
    train = [(row, y) for i, row, y, _ in examples if i < train_end]
    validation = [(row, y) for i, row, y, _ in examples if train_end <= i < test_start]
    holdout = [(i, row, y) for i, row, y, _ in examples if i >= test_start]
    models = {name: fit_validated(train, validation, keys) for name, keys in MODELS.items()}
    strength = predict([(row, y) for _, row, y in holdout], models[STRENGTH])
    result = {"cutoff": cutoff, "train_games": len(train), "validation_games": len(validation),
              "weights": {name: models[name].get(key) for name in models for key in (DENIAL, NET)
                          if key in models[name]},
              "holdout": {"All": evaluate(holdout, models)}}
    for label, width in CLOSE.items():
        close = [row for row, p in zip(holdout, strength) if abs(p - .5) <= width]
        result["holdout"][label] = evaluate(close, models)
    path = RUNTIME / ("later-pick-outcomes-smoke.json" if args.max_series else "later-pick-outcomes.json")
    save_json(path, result)
    print(f"Trained on {len(train)} games, validated on {len(validation)}. Fitted weights {result['weights']}.")
    for label, row in result["holdout"].items():
        print_result(label, row)
    print(f"\nSaved {path}.")


if __name__ == "__main__":
    main()
