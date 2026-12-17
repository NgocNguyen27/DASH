"""Audit locked game plans and compare the kit-only edge with observed results."""
import json
from collections import Counter, defaultdict
from random import Random

from draft_room.analysis.composition import edge
from draft_room.analysis.execution import game_plan
from draft_room.analysis.game_patterns import paired_rows
from draft_room.artifacts import save_json
from draft_room.domain.champions import Catalog
from draft_room.paths import RUNTIME


def audit(rows, catalog, cutoff):
    groups = defaultdict(list)
    plans, difficulty = Counter(), Counter()
    for a, b in paired_rows(rows):
        if a["side"] != "blue" or a["day"] < cutoff:
            continue
        for team, rival in ((a, b), (b, a)):
            roles = [{cid: role for role, cid in r["roles"].items()} for r in (team, rival)]
            read = game_plan(team["picks"], rival["picks"], *roles, catalog)
            if not all(read[key] for key in ("title", "plan", "watch", "fallback")):
                raise ValueError(f"Incomplete plan for {team['game']}")
            plans[read["title"]] += 1
            difficulty[read["execution"]] += 1
        score = edge(a["picks"], b["picks"])
        groups[a["game"].split(":")[0]].append(score if a["win"] else -score)

    def stats(series):
        values = [delta for games in series for delta in games]
        correct = sum(delta > 1e-9 for delta in values)
        calls = sum(abs(delta) > 1e-9 for delta in values)
        return {"games": len(values), "non_ties": calls, "correct": correct,
                "accuracy": correct / calls if calls else None}

    rng = Random(23)
    series = list(groups.values())
    draws = [stats(rng.choices(series, k=len(series)))["accuracy"] for _ in range(1000)]
    valid = sorted(v for v in draws if v is not None)
    interval = [valid[int(len(valid)*p)] for p in (.025, .975)] if valid else None
    return {**stats(series), "cutoff": cutoff, "series": len(groups), "accuracy95": interval,
            "plans": plans, "execution": difficulty}


def main():
    data = json.loads((RUNTIME / "grid-macro-scouting.json").read_text(encoding="utf-8"))
    result = audit(data["rows"], Catalog(RUNTIME / "champions.json"), "2026-01-24")
    save_json(RUNTIME / "composition-scout.json", result, indent=2)
    print(result)


if __name__ == "__main__":
    main()
