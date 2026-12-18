"""Bounded draft search. Scores are heuristic utilities, never opponent probabilities."""
from functools import lru_cache
from math import exp, log1p

from draft_room.analysis.advisory import explain
from draft_room.analysis.composition import edge
from draft_room.analysis.contextual import ban_scenarios, contextual_scores
from draft_room.analysis.packages import plan_packages
from draft_room.analysis.strategic import evaluate_layers
from draft_room.analysis.trade import response_tree
from draft_room.analysis.draft_strategy import DIVE, PEEL, RolePlans
from draft_room.analysis.responses import Demand
from draft_room.domain.champions import CARRY, ENGAGE, FRONTLINE, MAGIC, PAIRINGS
from draft_room.domain.state import blocked, other, schedule

GROUPS = (ENGAGE, FRONTLINE, MAGIC, CARRY)
# Champion -> known two-champion partners, so lookups need no per-ally frozensets.
PARTNERS = {}
for _pair in PAIRINGS:
    if len(_pair) == 2:
        _a, _b = _pair
        PARTNERS.setdefault(_a, set()).add(_b)
        PARTNERS.setdefault(_b, set()).add(_a)


def horizon(order, slot):
    """Include consecutive selections, the opposing rotation and our next response."""
    root = order[slot]
    seen_enemy = replied = False
    for i in range(slot + 1, len(order)):
        turn = order[i]
        if root["kind"] == "ban":
            # Play out remaining bans and the first two pick rotations.
            if turn["kind"] == "ban":
                continue
            if turn["phase"] != root["phase"] + 1:
                return i
            if turn["side"] != order[i - 1]["side"] and order[i - 1]["kind"] == "pick":
                if replied:
                    return i
                replied = True
        elif turn["phase"] != root["phase"]:
            return i
        elif turn["side"] != root["side"]:
            if replied:
                return i
            seen_enemy = True
        elif seen_enemy:
            replied = True
    return len(order)


def rotation_lines(state, catalog, home, enemy, roles, candidates, *, responses=None, forecast=None,
                   composition=False, explore=False, forecast_limit=3, forecast_scores=None, packages=False,
                   strategic=False, advisory=False):
    config = state["config"]
    order = schedule(config["first"])
    slot = len(state["actions"])
    if slot >= len(order) or (not candidates and forecast is None):
        return {}
    end = horizon(order, slot)
    demand = Demand(responses, state) if responses and responses.get("games") else None
    if end <= slot + 1 and not demand and forecast is None:
        return {}
    us = config["side"]
    sides = (us, other(us))
    plans = [RolePlans(catalog, roles or {}, team, state.get("historicalPatch", config.get("patch", "")))
             for team in (config["team"], config["opponent"])]
    picks = tuple(tuple(a["id"] for a in state["actions"] if a["kind"] == "pick" and a["side"] == side)
                  for side in sides)
    denied = blocked(state, catalog)
    pool = [r["id"] for r in catalog.rows if r["id"] not in denied]
    histories = (home, enemy)
    context = (contextual_scores(responses, state, order, plans, pool)
               if demand and responses.get("contextual") else None)
    values = []
    for side, history in enumerate(histories):
        def priority(cid):
            team = history["picks"].get(cid, 0) / (history["games"] + 8)
            patch = sum(plans[side].patch.get(cid, {}).values())
            archive = sum(plans[side].archive.get(cid, {}).values())
            comfort = not side and cid in config["comfort"]
            return 4 * team + .12 * log1p(patch) + .045 * log1p(archive) + .35 * comfort
        values.append({cid: priority(cid) for cid in pool})

    # Per-champion terms shared by search nodes. Each keeps the original float operation order.
    starts, ban_terms, demand_terms = {}, {}, {}

    # Search nodes rarely repeat, but later callers reuse root and next-pick keys. Memory is per call.
    @lru_cache(maxsize=None)
    def choices(side, ours, theirs, kind, index, previous, *, complete=False):
        target = side if kind == "pick" else 1 - side
        lineup, rival = (ours, theirs) if target == side else (theirs, ours)
        gaps = tuple(i for i, group in enumerate(GROUPS) if group.isdisjoint(lineup))
        if (target, gaps) not in starts:
            starts[target, gaps] = {cid: values[target][cid] + .09 * sum(cid in GROUPS[i] for i in gaps)
                                    for cid in pool}
        start = starts[target, gaps]
        partners = set().union(*(PARTNERS.get(ally, ()) for ally in lineup))
        need_peel = len(DIVE.intersection(rival)) >= 2
        ban = kind == "ban"
        if ban and side not in ban_terms:
            bans, games = histories[side]["bans"], histories[side]["games"] + 8
            ban_terms[side] = {cid: (.45 * values[side][cid], bans.get(cid, 0) / games) for cid in pool}
        if demand and (index, side, previous) not in demand_terms:
            base, link = demand.scores(index, side, previous)
            demand_terms[index, side, previous] = {cid: .65 * (base.get(cid, 0.) + link.get(cid, 0.)) for cid in pool}
        observed = demand_terms[index, side, previous] if demand else None
        adjustment = context(index, side, ours, theirs) if context else {}
        options = []
        for cid in pool:
            if cid in lineup or cid in rival:
                continue
            v = start[cid]
            if need_peel and cid in PEEL:
                v += .2
            if cid in partners:
                v += .28
            if ban:
                cost, used = ban_terms[side][cid]
                v -= cost
                v += used
            if demand:
                v = .55 * v + observed[cid]
            options.append((v + adjustment.get(cid, 0.), cid))
        options.sort(reverse=True)
        feasible = []
        for value, cid in options:
            if plans[target].plans((*lineup, cid)):
                feasible.append((value, cid))
                if not complete and len(feasible) >= max(len(candidates) + end - slot + 2,
                                                        forecast_limit if index == slot else 0):
                    break
        return feasible

    previous = state["actions"][-1]["id"] if slot else None
    if forecast is not None:
        ordered = choices(0, *picks, order[slot]["kind"], slot, previous)
        forecast.extend(cid for _, cid in ordered[:forecast_limit])
        if forecast_scores is not None:
            forecast_scores.extend(ordered[:forecast_limit])
    if not candidates or (not demand and end <= slot + 1):
        return {}

    def search(i, teams, unavailable, last):
        if i == end:
            return 0., (), edge(*teams) if composition else 0., ()
        turn = order[i]
        side = int(turn["side"] != us)
        kind = turn["kind"]
        branches = []
        for value, cid in choices(side, teams[side], teams[1-side], kind, i, last if demand else None):
            if cid in unavailable:
                continue
            updated = list(teams)
            if kind == "pick":
                updated[side] += (cid,)
            future, path, fit, alternatives = search(i + 1, tuple(updated), unavailable | {cid}, cid)
            gain = value * (.25 if kind == "ban" else 1)
            branches.append(((1 - 2 * side) * gain + .9 * future, (cid,) + path, value, fit,
                             tuple((cid,) + alt for alt in alternatives) if explore else ()))
            # Branch on the first counter-ban and both sides' first pick windows.
            if len(branches) >= (2 if i == slot + 1 or kind == "pick" else 1):
                break
        if not branches:
            return 0., (), 0., ()
        if side and demand and len(branches) > 1:
            # Blend the two strongest replies by relative observed demand.
            a, b = branches
            weight = 1 / (1 + exp(2 * (b[2] - a[2])))
            return (weight * a[0] + (1 - weight) * b[0], a[1],
                    weight * a[3] + (1 - weight) * b[3], (b[1], *a[4]) if explore else ())
        # Keep opponent forecasts independent of our execution preferences.
        branches.sort(key=lambda b: b[0] + (.4 * b[3] if not side else 0.), reverse=not side)
        score, path, _, fit, alternatives = branches[0]
        if explore and len(branches) > 1:
            alternatives = (branches[1][1], *alternatives)
        if side and len(branches) > 1:
            score = .75 * score + .25 * branches[1][0]
            fit = .75 * fit + .25 * branches[1][3]
        return score, path, fit, alternatives

    results = {}
    for cid in candidates:
        if cid not in values[0]:
            continue
        teams = picks
        if order[slot]["kind"] == "pick":
            if not plans[0].plans((*picks[0], cid)):
                continue
            teams = ((*picks[0], cid), picks[1])
        score, line, fit, alternatives = search(slot + 1, teams, {cid}, cid)
        if len(line) != end - slot - 1:
            continue
        moves = [{**order[i], "id": champ} for i, champ in enumerate(line, slot + 1)]
        results[cid] = {"utility": score, "moves": moves}
        if strategic and context:
            results[cid]["tree"] = response_tree(order, slot+1, end, us, choices, teams, cid)
        if explore:
            results[cid]["alternatives"] = [
                [{**order[i], "id": champ} for i, champ in enumerate(alt, slot + 1)]
                for alt in alternatives if len(alt) == len(line)]
        if composition:
            results[cid]["fit"] = fit
    if results:
        center = sum(row["utility"] for row in results.values()) / len(results)
        if composition:
            fit_center = sum(row["fit"] for row in results.values()) / len(results)
        if demand:
            base, link = demand.scores(slot, 0, previous)
            adjustment = context(slot, 0, *picks) if context else {}
            priority = {cid: base.get(cid, 0.) + link.get(cid, 0.) + adjustment.get(cid, 0.) for cid in results}
            mean = sum(priority.values()) / len(priority)
        for cid, row in results.items():
            row["points"] = round(max(-.35, min(.35, .35 * (row["utility"] - center))), 3)
            if demand:
                row["demand"] = round(max(-.45, min(.45, .4 * (priority[cid] - mean))), 3)
                row["points"] = round(row["points"] + row["demand"], 3)
            if composition:
                row["compositionPoints"] = round(max(-.18, min(.18, .14 * (row["fit"] - fit_center))), 3)
                row["points"] = round(row["points"] + row["compositionPoints"], 3)
    if packages and context:
        plan_packages(results, slot, picks, choices, search, order, end, responses, plans, previous)
    if strategic and context:
        evaluate_layers(results, state, order, slot, picks, plans, pool, roles, responses, catalog)
    if results and context and responses.get("banImpact") and order[slot]["kind"] == "ban":
        ban_scenarios(results, choices, picks, plans, order, slot, config)
    if results and context and advisory:
        if order[slot]["kind"] == "ban":
            ban_scenarios(results, choices, picks, plans, order, slot, config, advisory=True)
        explain(results, state, order, picks, plans, pool, responses, catalog)
    return results
