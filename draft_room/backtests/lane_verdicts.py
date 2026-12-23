"""Replay game plan lane verdicts and leans: was the called side ahead at 15:00?

Every lane is judged only from games on earlier days. Pick a lean threshold on the validation window
(the second half of 2025), then confirm it on 2026:

    python -m draft_room.backtests.lane_verdicts
"""
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import json

from draft_room.analysis import game_patterns as patterns
from draft_room.paths import RUNTIME

WINDOWS = {"validation": ("2025-07-01", "2026-01-01"), "holdout": ("2026-01-01", "9999")}
THRESHOLDS = (.2, .3, .4, .5, .6, .8)
PAIRS = []


class Names:
    @staticmethod
    def name(cid):
        return cid


def load():
    rows = json.loads((RUNTIME / "grid-macro-scouting.json").read_text(encoding="utf-8"))["rows"]
    PAIRS[:] = patterns.paired_rows(rows)


def judge(days):
    results = []
    for day in days:
        past = [pair for pair in PAIRS if pair[0]["day"] < day]
        base = patterns.baselines(past)
        for ours, theirs in PAIRS:
            if ours["day"] != day or ours["side"] != "blue":
                continue
            for group in patterns.LANE_GROUPS:
                card = patterns.lane_matchup(past, base, group, ours["roles"], theirs["roles"], Names)
                roles = ("Mid",) if card["label"] == "Mid lane" else group["gold"]
                gold = [patterns.lane_value(ours, role, "gold15") for role in roles]
                actual = None if None in gold else sum(gold)
                results.append((day, group["lane"], card["verdict"], bool(card.get("planEligible")), card["edge"],
                                card.get("aheadShare"), actual, card.get("lean")))
    return results


def score(rows):
    return f"{sum((edge > 0) == (actual > 0) for *_, edge, _, actual, _ in rows)}/{len(rows)}"


def main():
    load()
    days = sorted({row["day"] for row, _ in PAIRS if row["day"] >= WINDOWS["validation"][0]})
    with ProcessPoolExecutor(10, initializer=load) as pool:
        results = [row for part in pool.map(judge, [days[i::40] for i in range(40)]) for row in part]
    for window, (start, stop) in WINDOWS.items():
        rows = [row for row in results if start <= row[0] < stop]
        print(window, "lanes", len(rows), "verdicts", dict(Counter(row[2] for row in rows)))
        judged = [row for row in rows if row[3] and row[6]]
        called = [row for row in judged if row[2] in ("advantage", "disadvantage")]
        print("  clear calls", score(called), {lane: score([r for r in called if r[1] == lane]) for lane in ("Top", "Mid", "Bot")})
        for threshold in THRESHOLDS:
            leans = [row for row in judged if row[2] == "even" and abs(row[4]) >= threshold
                     and (row[5] is None or (row[5] >= .55 if row[4] > 0 else row[5] <= .45))]
            print(f"  lean at {threshold}", score(leans),
                  {lane: score([r for r in leans if r[1] == lane]) for lane in ("Top", "Mid", "Bot")})
        live = [row for row in judged if row[7]]
        print("  live leans", score(live))


if __name__ == "__main__":
    main()
