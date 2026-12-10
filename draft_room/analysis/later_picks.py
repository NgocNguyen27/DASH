"""Score likely opponent picks that a candidate clearly counters, or is clearly countered by, this game."""

from math import sqrt

from draft_room.analysis.recommend_evidence import reason
from draft_room.grid.scouting import LANING_ROLES, ordered_pair

LANE_GAMES = 5
LANE_CLEAR = 150
LANE_FULL = 350
HEAD_GAMES = 8
HEAD_CLEAR = 1.5
HEAD_FULL = 3.0
CAP = 1.0
SHOWN = 2


def ramp(value, clear, full):
    size = min(1.0, max(0.0, (abs(value) - clear) / (full - clear)))
    return size if value > 0 else -size


def lane_edge(scouting, cid, rival, lane):
    gold, games = scouting.data.get("lane", {}).get(f"{lane}|{ordered_pair(cid, rival)}", (0, 0))
    if games < LANE_GAMES:
        return 0.0, ""
    average = (gold if cid < rival else -gold) / games
    return (ramp(average * games / (games + 12), LANE_CLEAR, LANE_FULL),
            f"{average:+,.0f} {lane} gold, {games} games")


def head_to_head_edge(scouting, cid, rival):
    wins, games = scouting.data.get("versus", {}).get(ordered_pair(cid, rival), (0, 0))
    if games < HEAD_GAMES:
        return 0.0, ""
    won = wins if cid < rival else games - wins
    return ramp((2 * won - games) / sqrt(games), HEAD_CLEAR, HEAD_FULL), f"{won}/{games} wins head-to-head"


def counter_strength(scouting, cid, rival, lane):
    """Signed strength in [-1, 1]. Zero unless the record is clear and the sources agree."""
    edges = [edge for edge in (lane_edge(scouting, cid, rival, lane) if lane in LANING_ROLES else (0.0, ""),
                               head_to_head_edge(scouting, cid, rival)) if edge[0]]
    if not edges or len({edge[0] > 0 for edge in edges}) > 1:
        return 0.0, ""
    return max(edges, key=lambda edge: abs(edge[0]))


def later_pick_effects(row, chances, scouting, catalog, opponent, *, net=False):
    """Rows whose points sum to the uncapped value of denying likely opponent picks."""
    cid, lane = row["id"], row.get("primaryLane")
    if row["kind"] != "pick" or not scouting or not lane:
        return []
    name = catalog.name(cid)
    effects = []
    for rival, chance in chances.items():
        if rival == cid or lane not in catalog.by_id.get(rival, {}).get("roles", ()):
            continue
        strength, evidence = counter_strength(scouting, cid, rival, lane)
        if strength <= 0 and not (net and strength < 0):
            continue
        rival_name = catalog.name(rival)
        relation = (f"{name} clearly counters {rival_name} across GRID ({evidence})" if strength > 0
                    else f"{rival_name} clearly counters {name} across GRID ({evidence})")
        effects.append({**reason(
            f"{'Deny' if strength > 0 else 'Exposed to'} {rival_name}",
            f"{opponent} picks {rival_name} in {chance:.0%} of the projected drafts after this slot. "
            f"{relation}. Counter strength {abs(strength):.2f} of 1.",
            chance * strength, f"{rival_name} ({evidence})"), "champion": rival, "chance": round(chance, 3)})
    return sorted(effects, key=lambda entry: -abs(entry["points"]))


def later_pick_points(effects):
    return round(min(CAP, max(-CAP, sum(entry["points"] for entry in effects))), 3)
