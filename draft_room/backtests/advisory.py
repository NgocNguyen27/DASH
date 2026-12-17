"""Compare phase ranking with and without advisory search on each saved expanded prefix."""
from collections import Counter

from draft_room.analysis.phase_weights import PHASE_WEIGHTS, adjustment
from draft_room.analysis.rotation import rotation_lines
from draft_room.analysis.shortlist import context_bonus
from draft_room.analysis.strategic import attach_evidence
from draft_room.artifacts import save_json
from draft_room.backtests.responses import replay
from draft_room.domain.champions import Catalog
from draft_room.paths import RUNTIME


def evaluate(job):
    rows, data, roles = job
    roles = {**roles, "lane": data["lane"]}
    catalog = Catalog(RUNTIME / "champions.json")
    results = []
    for meta, state, home, enemy, options in rows:
        model = {**data, "poolSide": state["config"]["side"], "contextual": True}
        ids = [row["id"] for row in options]
        coverage = Counter()

        def score(advisory):
            lines = rotation_lines(state, catalog, home, enemy, roles, ids, responses=model,
                                   packages=meta["kind"] == "pick", explore=True, strategic=True, advisory=advisory)
            scores = []
            for option in options:
                cid = option["id"]
                line = lines.get(cid, {})
                row = {"rotationPoints": 0.}
                if line:
                    demand = line.get("demand", 0.)
                    row["rotationPoints"] = adjustment(context_bonus(option["contextRank"]), demand,
                        round(line["points"]-demand, 3), PHASE_WEIGHTS[meta["phase"]])
                    if advisory:
                        attach_evidence(row, line, "")
                        signals = row.get("strategySignals", {})
                        if any("points" in record for record in signals.values()):
                            raise ValueError("Advisory evidence exposed scoring points")
                        coverage.update(row.get("advisory", {}).keys())
                scores.append((cid, round(option["rankScore"] + row["rotationPoints"], 3)))
            return sorted(scores, key=lambda s: -s[1])

        old, new = score(False), score(True)
        if old != new:
            raise ValueError(f"Ranking changed in {meta['game']} after {len(state['actions'])} actions")
        results.append((meta, len(options), coverage, int(meta["actual"] in [c for c,_ in new[:3]])))
    return results


def main():
    rows, summary, smoke = replay(evaluate, expanded=True, with_lanes=True)
    coverage = Counter()
    for _, _, counts, _ in rows:
        coverage.update(counts)
    report = {key: summary[key] for key in ("cutoff", "series", "decisions")}
    report.update(candidates=sum(n for _, n, _, _ in rows), evidence=dict(coverage), changed=0,
                  hits={str(key): sum(hit for m,_,_,hit in rows if key in (m["kind"], m["phase"]))
                        for key in ("ban", "pick", 1, 2, 3, 4)})
    save_json(RUNTIME / ("advisory-smoke.json" if smoke else "advisory-backtest.json"), report, indent=2)
    print(report)


if __name__ == "__main__":
    main()
