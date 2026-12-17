"""Replay every saved rotation prefix with historical responses and both baselines."""
import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path

from draft_room.analysis.match_model import grid_database_signature
from draft_room.analysis.responses import ResponseHistory
from draft_room.analysis.rotation import rotation_lines
from draft_room.artifacts import save_json
from draft_room.backtests.archive import archive
from draft_room.backtests.outcome_ranking import difference_interval, per_series, summarize
from draft_room.domain.champions import Catalog
from draft_room.domain.state import blocked, other
from draft_room.grid.evaluate import read_results
from draft_room.grid.responses import release
from draft_room.grid.scouting import ordered_pair
from draft_room.paths import GRID_DB, RUNTIME


def snapshots(grouped, drafts, rows, lanes=None):
    """Advance by completion day. A game on a new day releases no part of its own series."""
    history = ResponseHistory()
    totals = defaultdict(lambda: [0, 0])
    prior = sorted((max(g.day for g in series), i) for i, series in enumerate(grouped))
    cursor = 0
    by_series = defaultdict(list)
    for row in rows:
        by_series[row[0]["series"]].append(row)
    for i in sorted(by_series):
        day = grouped[i][0].day
        while cursor < len(prior) and prior[cursor][0] < day:
            series = grouped[prior[cursor][1]]
            release(history, series, drafts)
            if lanes is not None:
                for game in series:
                    for role, a, b, gold in lanes.get(game.key, ()):
                        stat = totals[f"{role}|{ordered_pair(a, b)}"]
                        stat[0] += gold if a < b else -gold
                        stat[1] += 1
            cursor += 1
        teams = {name for g in grouped[i] for name in (g.a, g.b)}
        snapshot = history.snapshot(teams)
        if lanes is not None:
            snapshot["lane"] = {k: tuple(v) for k, v in totals.items()}
        yield by_series[i], snapshot


def evaluate_series(job):
    rows, data, roles = job
    catalog = Catalog(RUNTIME / "champions.json")
    results = []
    for meta, state, home, enemy, options in rows:
        ids = [r["id"] for r in options]
        actual = meta["actual"]
        counts = home["picks" if meta["kind"] == "pick" else "bans"]
        excluded = blocked(state, catalog)
        recent = sorted((r for r in catalog.rows if r["id"] not in excluded and counts.get(r["id"])),
                        key=lambda r: (-counts[r["id"]], r["name"]))

        def rank(champs):
            return champs.index(actual) + 1 if actual in champs else 0

        predictions = {"frequency": rank([r["id"] for r in recent[:3]])}
        ranks = {"original": rank(ids)}
        side = state["config"]["side"]
        hybrid = {**data, "poolSide": side}
        for key, model in (("rotation", None), ("sequence", {**data, "pools": {}}), ("history", data),
                           ("hybrid", hybrid), ("composition", hybrid)):
            forecast = []
            lines = rotation_lines(state, catalog, home, enemy, roles, ids,
                                   responses=model, composition=key == "composition",
                                   forecast=forecast if model is not hybrid else None)
            if model is hybrid:
                # Forecast this actor from the other team's perspective.
                rotation_lines(state, catalog, home, enemy, roles, [],
                               responses={**model, "poolSide": other(side)}, forecast=forecast,
                               composition=key == "composition")
            if key == "hybrid":
                control = {cid: info["points"] for cid, info in lines.items()}
            if key == "composition":
                meta = {**meta, "adjusted": any(info["points"] != control.get(cid, 0)
                                                for cid, info in lines.items())}
            predictions[key] = rank(forecast)

            def rerank(search_only):
                def score(row):
                    info = lines.get(row["id"], {})
                    bonus = info.get("points", 0) - (info.get("demand", 0) if search_only else 0)
                    return -round(row["rankScore"] + bonus, 3)
                return rank([r["id"] for r in sorted(options, key=score)])

            ranks[key] = rerank(False)
            if key == "history":
                ranks["reply_only"] = rerank(True)
        actions = state["actions"]
        reply = bool(actions and actions[-1]["side"] != state["config"]["side"])
        results.append((meta, ranks, predictions, reply))
    return results


def report(rows, index):
    output, groups = {}, {}
    for label in rows[0][index]:
        ranks = [r[index][label] for r in rows]
        groups[label] = per_series([(r[0], None) for r in rows], ranks)
        stats = summarize(groups[label])
        if index == 2:
            stats = {key: stats[key] for key in ("decisions", "top3", "mrr_at_3")}
        output[label] = dict(stats, top1=ranks.count(1)/len(rows))
    metrics = ("top3", "close_win_gap") if index == 1 else ("top3",)
    output["history_delta95"] = {label: {m: difference_interval(group, groups["history"], m)
                                         for m in metrics}
                                 for label, group in groups.items() if label != "history"}
    output["sequence_delta95"] = {label: difference_interval(group, groups["sequence"], "top3")
                                  for label, group in groups.items() if label not in ("history", "sequence")}
    output["composition_delta95"] = {m: difference_interval(groups["hybrid"], groups["composition"], m)
                                     for m in (("top3", "mrr_at_3", "win_gap", "close_win_gap")
                                               if index == 1 else ("top3",))}
    if index == 1:
        changes = [(r[1]["hybrid"], r[1]["composition"]) for r in rows]
        output["adjusted"] = sum(r[0]["adjusted"] for r in rows)
        output["rank_changes"] = sum(a != b for a, b in changes)
        output["gained"] = sum(a > 3 and 0 < b <= 3 for a, b in changes)
        output["lost"] = sum(b > 3 and 0 < a <= 3 for a, b in changes)
    return output


def align_prior_sides(state, series):
    """Saved prefixes store the archive's team A side, which may change across games."""
    name = state["config"]["team"].casefold()
    for game, prior in zip(series, state["games"]):
        if name not in (game.a, game.b):
            raise ValueError("Prior game team mismatch")
        prior["side"] = game.side_a if name == game.a else game.side_b
        if "winner_a" in prior:
            prior["winner"] = "us" if bool(prior["winner_a"]) == (name == game.a) else "them"


def replay(evaluator, *, expanded=False, validation=False, with_lanes=False):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("grid_root", type=Path)
    parser.add_argument("--workers", type=int, choices=range(1, 13), default=8)
    parser.add_argument("--max-series", type=int, default=0)
    args = parser.parse_args()
    catalog = Catalog(RUNTIME / "champions.json")
    grouped = read_results(args.grid_root, GRID_DB, catalog)
    records = archive(args.grid_root, grouped, catalog)
    drafts = records["drafts"]
    filename = "expanded-prefixes.json" if expanded else "rotation-prefixes.json"
    if expanded and args.max_series:
        filename = "expanded-prefixes-smoke.json"
    if validation:
        filename = "phase-validation-prefixes.json"
    saved = json.loads((RUNTIME / filename).read_text(encoding="utf-8"))
    if saved["roles"]["database"] != grid_database_signature(GRID_DB):
        parser.error("Database changed. Run draft_room.backtests.rotation again.")
    holdout = int(.75 * len(grouped))
    start = int(.60 * len(grouped)) if validation else holdout
    stop = holdout if validation else len(grouped)
    if args.max_series:
        stop = min(stop, start + args.max_series)
    if saved["roles"]["cutoff"] != grouped[start][0].day:
        parser.error("Wrong frozen role window for this replay")
    rows = []
    for row in saved["rows"]:
        meta, state = row[:2]
        i = meta["series"]
        if validation and (i >= holdout or max(g.day for g in grouped[i]) >= grouped[holdout][0].day):
            parser.error("Validation overlaps the test period")
        if (i < start or i >= len(grouped) or meta["game"] not in {g.key for g in grouped[i]}
                or meta["game"] not in drafts
                or drafts[meta["game"]][1][len(state["actions"])][2] != meta["actual"]):
            parser.error("Mismatched draft prefixes. Run draft_room.backtests.rotation again.")
        if i < stop:
            align_prior_sides(state, grouped[i])
            rows.append(row)
    jobs = ((batch, data, saved["roles"]) for batch, data in snapshots(
        grouped, drafts, rows, records["lane"] if with_lanes else None))
    results = []
    with ProcessPoolExecutor(args.workers) as pool:
        for i, batch in enumerate(pool.map(evaluator, jobs), 1):
            results.extend(batch)
            if i % 20 == 0:
                print(i, "series,", len(results), "decisions", flush=True)
    output = {"cutoff": grouped[start][0].day, "series": len({r[0]["series"] for r in results}),
              "decisions": len(results), "ranking": {}, "forecast": {}, "replies": {}}
    return results, output, args.max_series


def main():
    results, output, smoke = replay(evaluate_series)
    for key in ("ban", "pick", 1, 2, 3, 4):
        subset = [r for r in results if key in (r[0]["kind"], r[0]["phase"])]
        if not subset:
            continue
        metrics = output["ranking"][str(key)] = report(subset, 1)
        print(key, {k: round(v["top3"], 5) for k, v in metrics.items() if isinstance(v, dict) and "top3" in v
                    and isinstance(v["top3"], float)}, flush=True)
        if isinstance(key, str):
            output["forecast"][key] = report(subset, 2)
            output["replies"][key] = report([r for r in subset if r[3]], 2)
    path = RUNTIME / ("composition-smoke.json" if smoke else "composition-backtest.json")
    save_json(path, output, indent=2)
    print("Saved", path)


if __name__ == "__main__":
    main()
