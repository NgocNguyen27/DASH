"""Score paired decisions with identical root candidates and series bootstrap samples."""
from concurrent.futures import ProcessPoolExecutor
from functools import partial

from draft_room.artifacts import save_json
from draft_room.backtests.outcome_ranking import difference_interval, per_series, summarize
from draft_room.paths import RUNTIME


def compare(row, *, roles, catalog):
    from draft_room.analysis.rotation import rotation_lines
    meta, state, home, enemy, options = row
    lines = rotation_lines(state, catalog, home, enemy, roles, [r["id"] for r in options])
    ranked = sorted(options, key=lambda r: -round(r["rankScore"] + lines.get(r["id"], {}).get("points", 0), 3))

    def position(rows):
        return next((i for i, r in enumerate(rows, 1) if r["id"] == meta["actual"]), 0)

    return meta, position(options), position(ranked)


def evaluate(rows, roles, catalog, workers, smoke):
    score = partial(compare, roles=roles, catalog=catalog)
    with ProcessPoolExecutor(workers) as pool:
        results = list(pool.map(score, rows, chunksize=80))
    output = {}
    for key in ("ban", "pick", 1, 2, 3, 4):
        subset = [r for r in results if key in (r[0]["kind"], r[0]["phase"])]
        if not subset:
            continue
        stats = {}
        groups = []
        for index, label in enumerate(("baseline", "rotation"), 1):
            ranks = [r[index] for r in subset]
            groups.append(per_series([(r[0], None) for r in subset], ranks))
            stats[label] = dict(summarize(groups[-1]), top1=ranks.count(1)/len(ranks))
        stats["change95"] = {m: difference_interval(*groups, m) for m in ("top3", "mrr_at_3", "close_win_gap")}
        output[str(key)] = stats
        print(key, stats["baseline"]["top3"], stats["rotation"]["top3"], stats["change95"]["top3"], flush=True)
    save_json(RUNTIME / ("rotation-smoke.json" if smoke else "rotation-backtest.json"), output, indent=2)
