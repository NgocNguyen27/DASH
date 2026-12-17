"""Bounded two-pick planning. Never use the recorded continuation to choose a pair."""
from collections import Counter
from math import log1p

from draft_room.analysis.composition import edge
from draft_room.domain.champions import PAIRINGS


def plan_packages(lines, slot, picks, choices, search, order, end, responses, plans, last):
    """Compare both orders of feasible pairs and measure the risk of waiting.

    Consecutive picks can be secured together. Across a reply window, consider
    only partners still available in the simulated continuation.
    """
    if not lines or order[slot]["kind"] != "pick":
        return
    us = order[slot]["side"]
    partner_slot = next((i for i in range(slot+1, end) if order[i]["side"] == us), None)
    if partner_slot is None:
        return
    adjacent = partner_slot == slot + 1
    ours, theirs = picks
    root_scores = {cid: v for v, cid in choices(0, ours, theirs, "pick", slot, last)}
    pairs = Counter()
    for _, ids in responses.get("context", ()):
        pairs[ids[slot], ids[partner_slot]] += 1
    # Count steals only in independent simulations starting with a different lock.
    stolen = Counter(m["id"] for row in lines.values() for m in row["moves"][:partner_slot-slot-1])
    scores = {}
    for cid, row in lines.items():
        moves = row["moves"]
        if len(moves) < partner_slot-slot:
            continue
        reply = tuple(m["id"] for m in moves[:partner_slot-slot-1])
        rival = (*theirs, *reply)
        lineup = (*ours, cid)
        previous = reply[-1] if reply else cid
        options = choices(0, lineup, rival, "pick", partner_slot, previous)
        old = moves[partner_slot-slot-1]["id"]
        best = None
        for v, partner in options[:8]:
            if partner == cid or partner in rival or not plans[0].plans((*lineup, partner)):
                continue
            affinity = .22 * log1p(pairs[cid, partner] + .5*pairs[partner, cid])
            affinity += .16 * (frozenset((cid, partner)) in PAIRINGS)
            fit = edge((*lineup, partner), rival)
            # Only the order that secures the more time-sensitive champion gets credit.
            urgency = .0
            if adjacent:
                reverse = next((score for score, champ in choices(0, (*ours, partner), theirs,
                                                                  "pick", partner_slot, partner) if champ == cid), None)
                if reverse is not None and partner in root_scores and cid in root_scores:
                    urgency = max(-.35, min(.35, root_scores[cid] + v - root_scores[partner] - reverse))
            else:
                urgency = .5 * (stolen[cid] - stolen[partner]) / max(1, len(lines)-1)
            value = v + affinity + .22*fit + .35*urgency
            if best is None or value > best[0]:
                best = value, partner, urgency
        if best is None:
            continue
        value, partner, urgency = best
        # Refresh the rest of the rotation after a different second lock.
        if old != partner:
            _, path, _, _ = search(partner_slot+1, ((*lineup, partner), rival),
                                   {cid, partner, *reply}, partner)
            if len(path) != end - partner_slot - 1:
                continue
            ids = (*reply, partner, *path)
            row["packageMoves"] = [dict(order[i], id=c) for i,c in enumerate(ids, slot+1)]
        scores[cid] = value + .30*urgency
        row["package"] = {"partner": partner, "adjacent": adjacent, "previous": old,
                          "orderEdge": round(urgency, 3), "pairCount": pairs[cid, partner],
                          "reverseCount": pairs[partner, cid], "steals": stolen[cid],
                          "otherLines": len(lines)-1}
    if scores:
        center = sum(scores.values()) / len(scores)
        for cid, value in scores.items():
            lines[cid]["package"]["points"] = round(max(-.32, min(.32, .3*(value-center))), 3)
