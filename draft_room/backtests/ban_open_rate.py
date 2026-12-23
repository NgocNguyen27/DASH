"""Does ranking bans by "picked when open" help? A chronological replay of recorded bans.

Adds weight x threat (see analysis.open_rates) to the live ban rank and reports, for each weight, top-three
agreement with the recorded ban and the winner-minus-loser ranking gap. Each decision sees only games played
before its series. Choose the weight on the validation window, then confirm it on the holdout:

    python -m draft_room.backtests.ban_open_rate <grid_root> --validation
    python -m draft_room.backtests.ban_open_rate <grid_root>
"""
from contextlib import closing
import sqlite3
import sys

from draft_room.analysis.draft_strategy import RolePlans
from draft_room.analysis.open_rates import team_open_rates, threat
from draft_room.analysis.phase_weights import PHASE_WEIGHTS, adjustment
from draft_room.analysis.rotation import rotation_lines
from draft_room.analysis.shortlist import DEPTH, context_bonus
from draft_room.artifacts import save_json
from draft_room.backtests.outcome_ranking import difference_interval, per_series, summarize
from draft_room.backtests.responses import replay
from draft_room.domain.champions import Catalog
from draft_room.domain.state import other
from draft_room.paths import GRID_DB, RUNTIME

WEIGHTS = (0., .5, 1., 1.5, 2., 3.)


def evaluate(job):
    rows, data, roles = job
    catalog = Catalog(RUNTIME / "champions.json")
    results, rates = [], {}
    with closing(sqlite3.connect(f"{GRID_DB.resolve().as_uri()}?mode=ro", uri=True)) as db:
        for meta, state, home, enemy, options in rows:
            if meta["kind"] != "ban":
                continue
            config = state["config"]
            side, rival = config["side"], config["opponent"]
            series = meta["game"].split(":")[0]
            if (series, rival) not in rates:
                start = db.execute("SELECT min(played) FROM games WHERE series=?", (series,)).fetchone()[0]
                rates[series, rival] = team_open_rates(db, rival, catalog, before=start)
            opened = rates[series, rival]
            theirs = [a["id"] for a in state["actions"] if a["kind"] == "pick" and a["side"] != side]
            plans = RolePlans(catalog, roles, rival, "")
            model = {**data, "contextual": True}
            forecast = []
            rotation_lines(state, catalog, home, enemy, roles, [], responses={**model, "poolSide": other(side)},
                           forecast=forecast, forecast_limit=DEPTH)
            ranks = {cid: i for i, cid in enumerate(forecast, 1)}
            lines = rotation_lines(state, catalog, home, enemy, roles, [row["id"] for row in options],
                                   responses={**model, "poolSide": side})
            base, extra = {}, {}
            for row in options:
                line = lines.get(row["id"])
                demand = line.get("demand", 0.) if line else 0.
                base[row["id"]] = row["rankScore"] + (adjustment(
                    context_bonus(ranks.get(row["id"])), demand, round(line.get("points", 0.) - demand, 3),
                    PHASE_WEIGHTS[meta["phase"]]) if line else 0.)
                fits = not theirs or bool(plans.plans((*theirs, row["id"])))
                extra[row["id"]] = threat(opened.get(row["id"])) if fits else 0.
            record = {}
            for weight in WEIGHTS:
                ordered = sorted(base, key=lambda cid: -round(base[cid] + weight * extra[cid], 3))
                record[str(weight)] = ordered.index(meta["actual"]) + 1 if meta["actual"] in base else 0
            results.append((meta, record))
    return results


def main():
    validation = "--validation" in sys.argv
    if validation:
        sys.argv.remove("--validation")
    pairs, output, smoke = replay(evaluate, expanded=True, validation=validation)
    report = {"window": "validation" if validation else "holdout", **output, "phases": {}}
    for name, phases in (("all bans", (1, 3)), ("first bans", (1,)), ("second bans", (3,))):
        subset = [(meta, ranks) for meta, ranks in pairs if meta["phase"] in phases]
        records = [(meta, None) for meta, _ in subset]
        groups = {str(w): per_series(records, [ranks[str(w)] for _, ranks in subset]) for w in WEIGHTS}
        report["phases"][name] = {weight: {**summarize(group), "delta95": {
            metric: difference_interval(groups["0.0"], group, metric) for metric in ("top3", "win_gap", "close_win_gap")}}
            for weight, group in groups.items()}
        for weight, stats in report["phases"][name].items():
            print(name, weight, *(f"{key}={stats[key]:.4f}" for key in ("top3", "win_gap", "close_win_gap")),
                  *(f"{key}95=[{low:+.4f},{high:+.4f}]" for key, (low, high) in stats["delta95"].items()), flush=True)
    save_json(RUNTIME / f"ban-open-rate-{report['window']}{'-smoke' if smoke else ''}.json", report, indent=2)


if __name__ == "__main__":
    main()
