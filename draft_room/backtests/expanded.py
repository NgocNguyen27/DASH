"""Paired Stage 1 candidate retrieval and reranking ablations."""
from draft_room.analysis.rotation import rotation_lines
from draft_room.analysis.shortlist import context_bonus
from draft_room.artifacts import save_json
from draft_room.backtests.responses import replay
from draft_room.domain.champions import Catalog
from draft_room.paths import RUNTIME


def evaluate(job):
    rows, data, roles = job
    catalog = Catalog(RUNTIME / "champions.json")
    results = []
    for meta, state, home, enemy, options in rows:
        actual = meta["actual"]
        base = [row for row in options if not row["contextAdded"]]
        model = {**data, "poolSide": state["config"]["side"]}
        context = {**model, "contextual": True}

        def search(roots, responses):
            return rotation_lines(state, catalog, home, enemy, roles, [r["id"] for r in roots],
                                  responses=responses)

        def rank(roots, lines, rerank=False):
            def score(r):
                line = lines.get(r["id"])
                bonus = context_bonus(r["contextRank"]) if rerank and line else 0.
                points = round(line["points"] + bonus, 3) if line else 0.
                return -round(r["rankScore"] + points, 3)
            ordered = sorted(roots, key=score) if lines else roots
            return next((i for i, r in enumerate(ordered, 1) if r["id"] == actual), 0)

        original = rank(base, {})
        hybrid = search(base, model)
        stage = search(base, context)
        expanded = search(options, context) if len(options) > len(base) else stage
        ranks = {"original": original, "hybrid": rank(base, hybrid), "stage1": rank(base, stage),
                 "rerank12": rank(base, stage, True), "expanded": rank(options, expanded),
                 "optimized": rank(options, expanded, True)}
        results.append(({**meta, "slot": len(state["actions"]) + 1, "size": len(options)}, ranks))
    return results


def main():
    results, output, smoke = replay(evaluate, expanded=True)
    path = RUNTIME / ("expanded-smoke-rows.json" if smoke else "expanded-rows.json")
    save_json(path, {"rows": results, "summary": output})
    print("Saved", path)


if __name__ == "__main__":
    main()
