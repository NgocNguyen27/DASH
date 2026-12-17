"""Evaluate a response tree independently from the existing rotation forecast."""
from math import exp

from draft_room.analysis.composition import edge


def response_tree(order, start, end, us, choices, teams, root):
    """Maximize a blend of expected and worst-case value on our own turns."""
    def walk(i, picks, unavailable, last):
        if i == end:
            fit = .4 * edge(*picks)
            return fit, fit, (), 1
        turn = order[i]
        side = int(turn["side"] != us)
        kind = turn["kind"]
        branches = []
        for v, cid in choices(side, picks[side], picks[1-side], kind, i, last):
            if cid in unavailable:
                continue
            updated = list(picks)
            if kind == "pick":
                updated[side] += (cid,)
            result = walk(i+1, tuple(updated), unavailable | {cid}, cid)
            if result is None:
                continue
            expected, floor, path, count = result
            gain = (1-2*side) * v * (.25 if kind == "ban" else 1.)
            branches.append((gain + .9*expected, gain + .9*floor, (cid, *path), count, v))
            if len(branches) >= (2 if i == start or kind == "pick" else 1):
                break
        if not branches:
            return None
        if not side:
            return max(branches, key=lambda b: .65*b[0] + .35*b[1])[:4]
        weights = [exp(2*(b[4] - branches[0][4])) for b in branches]
        mean = sum(w*b[0] for w,b in zip(weights, branches))/sum(weights)
        worst = min(branches, key=lambda b: b[1])
        return mean, worst[1], worst[2], sum(b[3] for b in branches)

    if not any(t["side"] != us for t in order[start:end]):
        return None
    result = walk(start, teams, {root}, root)
    if result is None or result[3] < 2:
        return None
    expected, floor, path, count = result
    return {"expected": round(expected, 4), "floor": round(floor, 4), "paths": count,
            "worst": [dict(order[i], id=c) for i,c in enumerate(path, start)]}
