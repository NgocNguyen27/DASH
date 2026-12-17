"""Paired, prefix-only replay of the two experimental draft stages."""
from math import exp, log

from draft_room.analysis.rotation import rotation_lines
from draft_room.artifacts import save_json
from draft_room.backtests.responses import replay
from draft_room.domain.champions import Catalog
from draft_room.domain.state import blocked, other
from draft_room.paths import RUNTIME


def diagnostics(scores, actual, count):
    # Fixed temperature, with uniform mass for unsupported roles. Diagnostic only.
    if not scores:
        return [log(count), 1/count, 0]
    weights = {cid: exp(3 * (v-scores[0][0])) for v, cid in scores}
    scale = .98 / sum(weights.values())
    return [-log(.02/count + scale * weights.get(actual, 0)), .02/count + scale, int(scores[0][1] == actual)]


def evaluate(job):
    rows, data, roles = job
    catalog = Catalog(RUNTIME / "champions.json")
    results = []
    for meta, state, home, enemy, options in rows:
        ids = [r["id"] for r in options]
        actual = meta["actual"]
        side = state["config"]["side"]
        actions = state["actions"]
        denied = blocked(state, catalog)
        available = [r for r in catalog.rows if r["id"] not in denied]
        counts = home["picks" if meta["kind"] == "pick" else "bans"]
        recent = sorted((r for r in available if counts.get(r["id"])),
                        key=lambda r: (-counts[r["id"]], r["name"]))

        def rank(champs):
            return champs.index(actual) + 1 if actual in champs else 0

        ranks = {"original": rank(ids)}
        predictions = {"frequency": rank([r["id"] for r in recent])}
        diagnostics_by_mode = {}
        impact = 0
        for contextual in (False, True):
            key = "context" if contextual else "hybrid"
            model = {**data, "poolSide": side, "contextual": contextual, "banImpact": contextual}
            lines = rotation_lines(state, catalog, home, enemy, roles, ids, responses=model)
            forecast, scores = [], []
            rotation_lines(state, catalog, home, enemy, roles, [], responses={**model, "poolSide": other(side)},
                           forecast=forecast, forecast_limit=len(available), forecast_scores=scores)
            predictions[key] = rank(forecast)
            diagnostics_by_mode[key] = diagnostics(scores, actual, len(available))
            if contextual:
                # The ban adjustment is additive after search. Remove only this term for Stage 1.
                impact = sum(bool(line.get("banScenario", {}).get("points")) for line in lines.values())
                extended = ids + [cid for cid in forecast if cid not in ids][:8]
                meta = {**meta, "extended": rank(extended), "slot": len(actions)+1}

            def rerank(impact_enabled):
                def score(r):
                    line = lines.get(r["id"], {})
                    offset = 0 if impact_enabled else line.get("banScenario", {}).get("points", 0)
                    return -round(r["rankScore"] + round(line.get("points", 0)-offset, 3), 3)
                return rank([r["id"] for r in sorted(options, key=score)])

            ranks[key] = rerank(False)
            if contextual:
                ranks["combined"] = rerank(True)
        results.append((meta, ranks, predictions, bool(actions and actions[-1]["side"] != side),
                        diagnostics_by_mode, impact))
    return results


def main():
    results, output, smoke = replay(evaluate)
    path = RUNTIME / ("context-smoke-rows.json" if smoke else "context-rows.json")
    save_json(path, {"summary": output, "rows": results})
    print("Saved", path)


if __name__ == "__main__":
    main()
