"""Candidate-level strategy signals. Inputs are limited to the visible prefix and released series."""
from collections import Counter
from itertools import permutations
from math import log1p

from draft_room.analysis.draft_strategy import LANES
from draft_room.analysis.fearless_strategy import future_games
from draft_room.domain.champions import ROLES
from draft_room.domain.state import blocked
from draft_room.grid.scouting import ordered_pair

LAYERS = ("trade", "lane", "proficiency", "resources")


def clamp(v, limit):
    return round(max(-limit, min(limit, v)), 3)


def player_roles(profiles, planner):
    """Assign each of five observed players once, using role evidence across their pools."""
    if len(profiles) != len(ROLES) or any(not p for p in profiles):
        return {}
    masses = []
    for games in profiles:
        votes = Counter()
        for cid, _ in games:
            roles = planner.roles(cid)
            for role, weight in roles.items():
                votes[role] += weight / sum(roles.values())
        masses.append(votes)
    best = max(permutations(ROLES), key=lambda order: sum(log1p(m[r]) for m,r in zip(masses, order)))
    out = {}
    for i, (role, games) in enumerate(zip(best, profiles)):
        if masses[i][role] < .35*len(games):
            continue
        counts = Counter(cid for cid,_ in games)
        recent = Counter(cid for cid,_ in games[-12:])
        wins = Counter(cid for cid,w in games if w)
        known = Counter(cid for cid,w in games if w is not None)
        baseline = (sum(wins.values()) + 3)/(sum(known.values()) + 6)
        pool = {}
        for cid, count in counts.items():
            if role not in planner.roles(cid):
                continue
            # Shrink champion record toward this player's own smoothed win rate.
            residual = (wins[cid] - baseline*known[cid])/(known[cid]+12)
            familiarity = (count + recent[cid])/(len(games)+min(12,len(games))+12)
            pool[cid] = {"games": count, "recent": recent[cid], "index": i,
                         "form": round(residual, 3), "value": max(0., log1p(10*familiarity) + .6*residual)}
        out[role] = pool
    return out


def proficiency(cid, assignments, players):
    feasible = {p[cid] for p in assignments}
    evidence = [(players[r][cid]["value"],r) for r in feasible if cid in players.get(r, {})]
    if not evidence:
        return None
    value, role = max(evidence)
    record = players[role][cid]
    flex = sorted(r for _,r in evidence if players[r][cid]["games"] >= 2)
    points = .16*value + .045*max(0,len(flex)-1)
    return {**record, "value": round(value,3), "role": role, "flex": flex, "points": clamp(points, .22)}


def resource_loss(players, locked, expected):
    """Marginal depth lost when one champion becomes unavailable to both rosters."""
    costs = {}
    for role, pool in players.items():
        options = sorted(((r["value"], cid) for cid,r in pool.items() if cid not in locked), reverse=True)
        for i, (value, cid) in enumerate(options):
            if i >= expected:
                break
            # Each future game spends one more option. A removal promotes every
            # remaining backup one place, including a fractional last game.
            loss = sum((options[j][0] - (options[j+1][0] if j+1 < len(options) else 0.))
                       * min(1., max(0., expected-j)) for j in range(i,len(options)) if j < expected)
            if loss > costs.get(cid, {}).get("loss", 0):
                costs[cid] = {"role": role, "loss": round(loss, 4), "depth": len(options)}
    return costs


def lane_signal(cid, assignments, rival, enemy_plan, planner, pool, lanes, order, slot, home):
    if not assignments or not enemy_plan:
        return None
    role = assignments[0][cid]
    if role not in LANES:
        return None
    def matchup(enemy):
        gold, n = lanes.get(f"{role}|{ordered_pair(cid, enemy)}", (0., 0))
        if n < 3:
            return None
        return gold * (1 if cid < enemy else -1) / (n+8), n

    # A lane is revealed only if the opponent cannot flex that champion away.
    revealed = next((c for c in rival if all(p.get(c) == role for p in enemy_plan)), None)
    if revealed:
        read = matchup(revealed)
        if not read:
            return None
        gold, n = read
        return {"role": role, "mode": "revealed", "opposing": revealed, "games": n,
                "gold": round(gold), "points": clamp(gold/1300, .24)}
    if not any(t["kind"] == "pick" and t["side"] != home for t in order[slot+1:]):
        return None
    dangers = []
    for enemy in pool:
        if enemy == cid:
            continue
        read = matchup(enemy)
        if read and any(p.get(enemy) == role for p in planner.plans((*rival,enemy))):
            dangers.append((*read,enemy))
    if not dangers:
        return None
    gold, n, opposing = min(dangers)
    # Keep the counterpick open when another allied pick remains in this phase.
    later = any(t == order[slot] for t in order[slot+1:])
    preserve = later and any(t["kind"] == "pick" and t["side"] != home and
                             any(f == order[slot] for f in order[i+1:])
                             for i,t in enumerate(order[slot+1:], slot+1))
    penalty = min(0., gold)/1500 * (1.4 if preserve else 1.)
    return {"role": role, "mode": "preserve" if preserve else "blind", "opposing": opposing,
            "gold": round(gold), "games": n, "points": clamp(penalty, .25)}


def evaluate_layers(lines, state, order, slot, picks, planners, pool, roles, model, catalog):
    config = state["config"]
    pick = order[slot]["kind"] == "pick"
    target = 0 if pick else 1
    profiles = model.get("profiles", {})
    rosters = [player_roles(profiles.get(config[k].casefold(), []), planners[i])
               for i,k in enumerate(("team", "opponent"))]
    expected = future_games(state)[1] if pick else 0.
    costs = None
    if expected > 0 and all(rosters):
        # Today's bans expire. Picks in prior games and this game's locks do not.
        locked = set(blocked({**state, "actions": []}, catalog)) | set(picks[0]) | set(picks[1])
        costs = [resource_loss(players, locked, expected) for players in rosters]
    rival = picks[1]
    enemy_plan = planners[1].plans(rival)
    values = {}
    for cid, line in lines.items():
        info = line["strategy"] = {}
        if result := line.pop("tree", None):
            info["trade"] = result
            # Only add the residual versus the existing expected continuation.
            values[cid] = .65*result["expected"] + .35*result["floor"] - line["utility"]
        assignments = planners[target].plans((*picks[target], cid))
        if record := proficiency(cid, assignments, rosters[target]):
            info["proficiency"] = record
        if pick and order[slot]["phase"] == 4:
            lane = lane_signal(cid, assignments, rival, enemy_plan, planners[1], pool,
                               (roles or {}).get("lane", {}), order, slot, config["side"])
            if lane:
                info["lane"] = lane
        if costs:
            own, enemy = (c.get(cid, {}) for c in costs)
            impact = enemy.get("loss",0.) - own.get("loss",0.)
            info["resources"] = {"ours": own, "theirs": enemy, "expected": round(expected,2),
                                 "points": clamp(.22*impact, .18)}
    if values:
        mean = sum(values.values()) / len(values)
        for cid,v in values.items():
            lines[cid]["strategy"]["trade"]["points"] = clamp(.4*(v-mean), .24)


def strategy_points(signals, mode):
    return round(sum(s["points"] for k,s in signals.items() if mode in (k,"all")), 3)


def attach_evidence(row, line, mode):
    """Keep advisory records out of the score and omit their experimental point values."""
    if line.get("advisory"):
        row["advisory"] = line["advisory"]
    if "package" in line:
        row["packageMoves"] = line.get("packageMoves", line["moves"])
        if "package" not in row:
            row["explorationPackage"] = {k: v for k, v in line["package"].items() if k != "points"}
    signals = line.get("strategy", {})
    if not signals:
        return
    row["strategySignals"] = {
        key: evidence if mode in ("all", key) else {k: v for k, v in evidence.items() if k != "points"}
        for key, evidence in signals.items()
    }
    if mode:
        row["signalPoints"] = strategy_points(signals, mode)
        row["rotationPoints"] = round(row["rotationPoints"] + row["signalPoints"], 3)
