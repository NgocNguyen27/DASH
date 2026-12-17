"""Recompute search features for validation or paired holdout analysis."""
from functools import partial

from draft_room.analysis.rotation import rotation_lines
from draft_room.analysis.shortlist import context_bonus
from draft_room.artifacts import save_json
from draft_room.backtests.responses import replay
from draft_room.domain.champions import Catalog
from draft_room.paths import RUNTIME


def evaluate(job, validation, strategic=False):
    rows, data, roles = job
    if strategic:
        roles = {**roles, "lane": data["lane"]}
    catalog = Catalog(RUNTIME / "champions.json")
    results = []
    for meta, state, home, enemy, options in rows:
        base = [r for r in options if not r["contextAdded"]]
        model = {**data, "poolSide": state["config"]["side"]}
        context = {**model, "contextual": True}
        slot = len(state["actions"])

        def search(roots, responses, packages=False):
            return rotation_lines(state, catalog, home, enemy, roles, [r["id"] for r in roots],
                                  responses=responses, packages=packages, strategic=strategic and packages)

        def baseline(lines):
            ordered = sorted(base, key=lambda r: -round(r["rankScore"] + lines.get(r["id"], {}).get("points", 0), 3))
            return next((i for i, r in enumerate(ordered, 1) if r["id"] == meta["actual"]), 0)

        controls = {} if validation else {"original": baseline({}), "hybrid": baseline(search(base, model)),
                                          "stage1": baseline(search(base, context))}
        lines = search(options, context, packages=not validation)
        features = []
        for r in options:
            line = lines.get(r["id"], {})
            demand = line.get("demand", 0.)
            future = round(line.get("points", 0.) - demand, 3)
            bonus = context_bonus(r["contextRank"]) if line else 0.
            info = line.get("package", {})
            features.append([r["id"], r["rankScore"], bonus, demand, future, info.get("points", 0.),
                             info.get("previous"), info.get("partner")])
        record = ({**meta, "slot": slot+1}, controls, features)
        if strategic:
            details = {cid: line["strategy"] for cid, line in lines.items() if line.get("strategy")}
            record = (*record, details)
        results.append(record)
    return results


def main(validation=False, strategic=False):
    results, output, smoke = replay(partial(evaluate, validation=validation, strategic=strategic),
                                    expanded=True, validation=validation, with_lanes=strategic)
    name = "phase-validation" if validation else "phase-holdout"
    if strategic:
        name = "strategy-layers"
    path = RUNTIME / (name + ("-smoke" if smoke else "") + "-features.json")
    save_json(path, {"summary": output, "rows": results})
    print("Saved", path)


if __name__ == "__main__":
    main()
