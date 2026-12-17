"""Fit phase weights only on the earlier validation window."""
from itertools import product
import json

from draft_room.analysis.phase_weights import UNIT, order_options
from draft_room.artifacts import save_json
from draft_room.paths import RUNTIME


def tune(rows):
    def quality(weights):
        hits = reciprocal = 0
        for actual, options in rows:
            for rank, row in enumerate(order_options(options, weights)[:3], 1):
                if row[0] == actual:
                    hits += 1
                    reciprocal += 1/rank
                    break
        n = len(rows)
        penalty = .001 * sum((v-1)**2 for v in weights)
        return (hits + .35 * reciprocal)/n - penalty, hits/n, reciprocal/n

    grid = product((.75, 1., 1.5, 2., 2.5, 3.), (.5, 1., 1.5), (0., .5, 1., 1.5))
    best = max(grid, key=quality)
    return {"weights": best, "before": quality(UNIT)[1:], "after": quality(best)[1:], "decisions": len(rows)}


def main():
    data = json.loads((RUNTIME / "phase-validation-features.json").read_text(encoding="utf-8"))
    result = {}
    for phase in range(1, 5):
        sample = [(m["actual"], options) for m, _, options in data["rows"] if m["phase"] == phase]
        result[phase] = tune(sample)
        print(phase, result[phase], flush=True)
    save_json(RUNTIME / "phase-tuning.json", {"summary": data["summary"], "phases": result}, indent=2)


if __name__ == "__main__":
    main()
