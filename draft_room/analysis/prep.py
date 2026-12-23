"""What the coaching staff knows that match data does not: who is playing, and which champions they have ready.

Readiness changes our own suggestions. A ready champion ranks higher and may use the role it was practised in,
even with no official games (a scrim pick). A situational champion ranks lower. One marked not practised is
never suggested to us. None of it changes what we expect the opponent to do.
"""
from draft_room.domain.state import READINESS

READY, SITUATIONAL, UNPRACTISED = READINESS
# In the scored shortlist about .5 separates the first card from the fifth.
POINTS = {READY: .6, SITUATIONAL: -.4}
# Banning a champion we prepared costs us the pick.
BAN_COST = -.3
# A ready pick this close to the top suggestion takes the last card.
CARD_GAP = 1.0
# Practice games credited to the role a ready champion was prepared in.
PRACTICE_GAMES = 5
# Appearances kept per player, matching the pools built from GRID history.
POOL_GAMES = 45


def levels(config):
    """{champion: best readiness across roles}."""
    result = {}
    for champions in (config.get("readiness") or {}).values():
        for cid, level in champions.items():
            if cid not in result or READINESS.index(level) < READINESS.index(result[cid]):
                result[cid] = level
    return result


def prepared_role(config, cid):
    """The role a champion was marked ready in, with the player's name when the roster has it."""
    for role, champions in (config.get("readiness") or {}).items():
        if champions.get(cid) == READY:
            return role
    return None


def with_ready_comfort(state):
    """Ready champions count as comfort picks, so they reach the scored shortlist."""
    config = state["config"]
    ready = [cid for cid, level in levels(config).items() if level == READY]
    if not ready:
        return state
    return {**state, "config": {**config, "comfort": list(dict.fromkeys([*config["comfort"], *ready]))}}


def with_practised_roles(roles, config):
    """Credit the roles our ready champions were practised in, so they are eligible there."""
    ready = [(role, cid) for role, champions in (config.get("readiness") or {}).items()
             for cid, level in champions.items() if level == READY]
    if not ready:
        return roles
    team = config["team"].casefold()
    lanes = dict((roles.get("teams") or {}).get(team, {}))
    for role, cid in ready:
        counts = dict(lanes.get(cid, {}))
        counts[role] = max(counts.get(role, 0), PRACTICE_GAMES)
        lanes[cid] = counts
    return {**roles, "teams": {**(roles.get("teams") or {}), team: lanes}}


def apply_readiness(rows, kind, config, *, focus=None):
    """Score rows by readiness and drop champions we have not practised from our own picks."""
    marked = levels(config)
    if not marked:
        return rows
    for row in rows:
        level = marked.get(row["id"])
        row["readiness"] = level
        row["readinessPoints"] = (POINTS.get(level, 0.) if kind == "pick" else BAN_COST if level == READY else 0.)
    if kind != "pick":
        return rows
    kept = [row for row in rows if row["readiness"] != UNPRACTISED or row["id"] == focus]
    return kept or rows


def readiness_text(level, kind):
    if kind == "ban":
        return "We have this ready ourselves, so the ban costs us a pick." if level == READY else ""
    return {READY: "Marked ready by the coaching staff.",
            SITUATIONAL: "Marked situational: pick it only when the draft asks for it.",
            UNPRACTISED: "Marked not practised."}.get(level, "")


def player_history(archive, name):
    """A player's games on any team, newest first: [(row, role, champion)]."""
    wanted = name.strip().casefold()
    found = []
    for row in archive or ():
        for role, info in (row.get("players") or {}).items():
            if isinstance(info, dict) and str(info.get("name") or "").strip().casefold() == wanted:
                if cid := (row.get("roles") or {}).get(role):
                    found.append((row, role, cid))
    return sorted(found, key=lambda item: (item[0]["day"], item[0]["game"]), reverse=True)


def with_rosters(responses, config, archive):
    """Swap in the lineup the coach set, using each named player's own GRID games."""
    overrides = {config[key].casefold(): names for key, names in (config.get("roster") or {}).items() if names}
    if not responses or not overrides:
        return responses
    result = {**responses, **{key: dict(responses.get(key) or {}) for key in ("pools", "rosters", "profiles")}}
    for team, names in overrides.items():
        labels = [dict(row) for row in result["rosters"].get(team, [])]
        pools = list(result["pools"].get(team, []))
        profiles = list(result["profiles"].get(team, []))
        for index, label in enumerate(labels):
            name = names.get(label.get("role"))
            if not name or name.casefold() == str(label.get("name") or "").strip().casefold():
                continue
            games = player_history(archive, name)[:POOL_GAMES]
            counts = {}
            for _, _, cid in games:
                counts[cid] = counts.get(cid, 0) + 1
            labels[index] = {"name": name, "role": label["role"], "day": games[0][0]["day"] if games else "",
                             "substitute": True}
            if index < len(pools):
                pools[index] = counts
            if index < len(profiles):
                profiles[index] = [[cid, int(bool(row["win"]))] for row, _, cid in games]
        result["rosters"][team], result["pools"][team], result["profiles"][team] = labels, pools, profiles
    return result
