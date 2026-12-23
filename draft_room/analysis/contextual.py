"""Contextual demand and paired ban scenarios. All inputs must predate the decision."""
from collections import Counter
from functools import lru_cache
from math import log1p, prod

from draft_room.analysis.composition import edge
from draft_room.domain.champions import ROLES


def open_roles(planner, lineup):
    """Marginalize over flexible lanes using the same weights as RolePlans."""
    plans = planner.plans(lineup)
    masses = [(set(p.values()), prod(planner.roles(cid)[role] for cid, role in p.items())) for p in plans]
    total = sum(weight for _, weight in masses)
    if not total:
        return {role: 1. for role in ROLES}
    return {role: sum(w for used, w in masses if role not in used) / total for role in ROLES}


def contextual_scores(data, state, order, planners, pool):
    config = state["config"]
    names = [config[key].casefold() for key in ("team", "opponent")]
    slot = len(state["actions"])
    sequence = [m["id"] for m in state["actions"]]
    games = data.get("context", ())
    earlier = [Counter(), Counter()]
    for game in state["games"]:
        for m in game["actions"]:
            if m["kind"] == "ban":
                earlier[int(m["side"] != game["side"])][m["id"]] += 1

    @lru_cache(None)
    def evidence(index):
        """Per-game picks, actor-relative weights, and champion -> game positions for allies and rivals."""
        actor = int(order[index]["side"] != order[0]["side"])
        allies = [i for i in range(index) if order[i]["kind"] == "pick" and order[i]["side"] == order[index]["side"]]
        rivals = [i for i in range(index) if order[i]["kind"] == "pick" and order[i]["side"] != order[index]["side"]]
        ally_games, rival_games = {}, {}
        for n, (_, ids) in enumerate(games):
            for c in {ids[i] for i in allies}:
                ally_games.setdefault(c, []).append(n)
            for c in {ids[i] for i in rivals}:
                rival_games.setdefault(c, []).append(n)
        pairs = [index == slot and slot >= 2 and list(ids[index-2:index]) == sequence[-2:] for _, ids in games]
        weights = [.5 + .5 * (n + 1) / len(games) for n in range(len(games))]
        return ([ids[index] for _, ids in games], [teams[actor] for teams, _ in games], ally_games, rival_games,
                pairs, weights)

    @lru_cache(None)
    def terms(index, side):
        # Each game's weight without lineup matches; scores() replaces only the matching games.
        cids, teams, _, _, pairs, weights = evidence(index)
        hits = [team == names[side] for team in teams]
        return [weight * (.12 + 0 + 2 * pair + 1.5 * hit) for weight, pair, hit in zip(weights, pairs, hits)], hits

    @lru_cache(None)
    def lane_mass(target):
        planner = planners[target]
        rows = []
        for cid in pool:
            roles = planner.roles(cid)
            rows.append((cid, tuple(roles.items()), sum(roles.values())))
        return rows

    @lru_cache(None)
    def fit(target, lineup):
        chances = open_roles(planners[target], lineup)
        scores = {}
        for cid, roles, mass in lane_mass(target):
            chance = sum(chances[r] * v for r, v in roles) / mass if mass else 0.
            scores[cid] = .38 * (chance - 1)
        return scores

    @lru_cache(None)
    def scores(index, side, ours, theirs):
        ban = order[index]["kind"] == "ban"
        target = 1-side if ban else side
        result = fit(target, theirs if ban else ours).copy()
        # Discount incidental co-occurrence and shrink repeated evidence.
        cids, _, ally_games, rival_games, pairs, weights = evidence(index)
        weighted, hits = terms(index, side)
        matches = {}
        for lineup, positions in ((ours, ally_games), (theirs, rival_games)):
            for c in lineup:
                for n in positions.get(c, ()):
                    matches[n] = matches.get(n, 0) + 1
        if matches:
            weighted = weighted.copy()
            for n, k in matches.items():
                weighted[n] = weights[n] * (.12 + k + 2 * pairs[n] + 1.5 * hits[n])
        counts = {}
        for cid, value in zip(cids, weighted):
            counts[cid] = counts.get(cid, 0) + value
        for cid, n in counts.items():
            if cid in result:
                result[cid] += .21 * log1p(n)
        if ban:
            for cid, n in earlier[side].items():
                if cid in result:
                    result[cid] += .26 * log1p(n)
        return result
    return scores


def ban_scenarios(results, choices, picks, planners, order, slot, config, *, advisory=False):
    """Compare allowing a threat with removing it, holding the current locks fixed.

    Evaluate the next pick window, including a pivot to another role. Subsequent
    bans are left to the normal rotation search. Values are utilities, not odds.
    """
    next_pick = [next(i for i in range(slot+1, len(order)) if order[i]["kind"] == "pick"
                      and (order[i]["side"] == config["side"]) == (s == 0)) for s in range(2)]
    a, b = picks
    ours = choices(0, a, b, "pick", next_pick[0], None, complete=True)
    rivals = choices(1, b, a, "pick", next_pick[1], None, complete=True)
    if not ours or not rivals:
        return

    @lru_cache(None)
    def scenario(cid, denied):
        # Pair two distinct picks. Selection order changes the opportunity cost below.
        possible = [(v, c) for v, c in ours if c != denied and c != cid][:4]
        if not possible:
            return None
        value, response = max((v + .32 * edge(frozenset((*a, c)), frozenset((*b, cid))), c)
                              for v, c in possible)
        return value, response

    def value(cid, priority, denied):
        answer = scenario(cid, denied)
        if answer:
            return priority - answer[0], answer[1]

    for cid, row in results.items():
        preferred = next((v for v, c in rivals if c == cid), None)
        if preferred is None:
            continue
        allow = value(cid, preferred, None)
        if not allow:
            continue
        role = planners[1].plans((*b, cid))[0][cid]
        alternatives = []
        same_role = None
        for v, alt in rivals:
            if alt == cid:
                continue
            same = any(p.get(alt) == role for p in planners[1].plans((*b, alt)))
            if same and same_role is None:
                same_role = alt
            if len(alternatives) < 3 or alt == same_role:
                replacement = value(alt, v, cid)
                if replacement:
                    alternatives.append((replacement[0], alt, replacement[1]))
            if len(alternatives) >= 3 and same_role:
                break
        if not alternatives:
            continue
        after, pivot, reply = max(alternatives)
        gap = allow[0] - after
        # A low-priority threat is unlikely to be taken even if left up.
        demand = 1 / (1 + 3 * max(0., rivals[0][0] - preferred))
        own = next((v for v, c in ours if c == cid), None)
        cost = max(0., own - ours[0][0] + .35) if own is not None else 0.
        priority = next_pick[0] < next_pick[1]
        if cid in config["comfort"] or cid in config.get("plannedPicks", ()):
            cost += .25
        if advisory:
            row.setdefault("advisory", {})["ban"] = {
                "role": role, "sameRole": same_role, "replacement": pivot,
                "allowReply": allow[1], "banReply": reply, "first": priority,
                "ownPriority": cost > 0, "gap": round(gap, 3)}
            continue
        bonus = .38 * demand * gap - (.42 if priority else .18) * cost
        points = round(max(-.24, min(.24, bonus)), 3)
        row["banScenario"] = {"role": role, "sameRole": same_role, "replacement": pivot,
                              "allowReply": allow[1], "banReply": reply, "gap": round(gap, 3),
                              "cost": round(cost, 3), "points": points}
        row["points"] = round(row["points"] + points, 3)
