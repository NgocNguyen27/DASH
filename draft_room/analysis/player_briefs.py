"""Three instructions per player for the one-page brief: their lane, the jungle plan, and their job in fights."""
from draft_room.analysis.composition import ACCESS, CLEAR, DPS, FRONT, GUARD, HYPERCARRY, POKE, SIDE, START
from draft_room.domain.champions import ROLES

# First match wins: the job a champion most often has to do in this plan.
JOBS = {
    "Protect the carry": ((HYPERCARRY, "You are the win condition. Farm safely and only step up behind your protection."),
                          (GUARD, "Stay next to the carry. Save your defensive cooldown for their first diver.")),
    "Coordinated dive": ((START, "You start the dive. Call one target and wait until the second diver is in range."),
                         (ACCESS, "Follow the opener onto the same target. Don't enter from another angle on your own.")),
    "Siege and zone": ((POKE, "Hit the entrance before the objective starts. Never step past your front line to do it."),
                       (GUARD, "Hold your cooldowns for whoever dives the poke champions.")),
    "Side-lane pressure": ((SIDE, "Push a side wave and stay alive. Leave as soon as two defenders are missing."),
                           (CLEAR, "Clear mid quickly so the side push is safe.")),
    "Front to back": ((DPS, "Hit the closest safe target. Keep the front line between you and them."),
                      (FRONT, "Stand between their team and our damage. Don't chase.")),
    "Catch and convert": ((START, "Catch one isolated player, and only when follow-up is in range."),
                          (POKE, "Chip them before the catch, so the first hit ends the fight.")),
}
FALLBACK = ((START, "Start fights only when two teammates can follow."), (HYPERCARRY, "Stay alive. Your damage decides late fights."),
            (GUARD, "Keep your cooldowns for their first diver."), (FRONT, "Take the first hits and hold the entrance."),
            (POKE, "Chip them before each objective."), (CLEAR, "Keep mid pushed so we move first."),
            (ACCESS, "Join fights second, onto the target that is already caught."))
LANE_TEXT = {
    "advantage": "You have the edge in this matchup. Use it to push first, then move with your jungler.",
    "ahead": "Slight edge on record. Take the push when it is free, but don't force a kill.",
    "even": "Even on record. Keep your health and waves, and don't force a lead.",
    "behind": "Slightly behind on record. Farm what is safe and keep even on levels.",
    "disadvantage": "They have the edge in this matchup. Play for waves, not trades, and ask for cover before a dive.",
    "thin": "Little data on this matchup. Play the first waves safely and tell the team what you see.",
}
JUNGLE_TEXT = {
    "play": "The jungle plays for you. Build a wave to push when they arrive, then move to the river together.",
    "cover": "The jungle covers you against dives. Call missing players early and don't start fights alone.",
    "leave": "You play without early jungle help. Give up a wave before you risk a death.",
}


def job(cid, plan):
    for champions, text in (*JOBS.get(plan, ()), *FALLBACK):
        if cid in champions:
            return text
    return "Stay with the group and follow the main call."


def build_briefs(patterns, plan, our_plan, their_plan, catalog):
    """[{role, id, against, player, lines}] in lane order. Lines are short and come from the game plan."""
    ours, theirs = ({role: cid for cid, role in lineup.items()} for lineup in (our_plan, their_plan))
    if len(ours) != len(ROLES) or len(theirs) != len(ROLES):
        return []
    patterns = patterns or {}
    lanes = {card["lane"]: card for card in patterns.get("lanes") or []}
    calls = {row["lane"]: row["call"] for row in patterns.get("jungle") or []}
    watch, names = patterns.get("watch") or {}, (patterns.get("names") or {}).get("ours") or {}
    briefs = []
    for role in ROLES:
        lines = []
        if role == "Jungle":
            by_call = {call: lane.lower() for lane, call in calls.items()}
            if by_call:
                measured = any(row["measured"] for row in patterns["jungle"] if row["call"] == "play")
                first = f"Play for {by_call['play']} first" if measured else f"Start {by_call['play']} by default"
                lines.append(f"{first}, cover {by_call['cover']}, and leave {by_call['leave']} "
                             "alone early.")
            lines += [watch[key] for key in ("jungler", "objective") if watch.get(key)]
            if by_call and len(lines) < 2:
                lines.append(f"Be near {by_call['cover']} on the second and third waves, when a dive is most likely.")
        else:
            lane = "Bot" if role == "Support" else role
            if lane in lanes:
                card = lanes[lane]
                known = card["source"] == "matchup" and not card.get("thin") and card["verdict"] != "unknown"
                lines.append(LANE_TEXT[card.get("lean") or card["verdict"] if known else "thin"])
            if role == "Support":
                if text := watch.get("theirRoam") or watch.get("ourRoam"):
                    lines.append(text)
            elif lane in calls:
                lines.append(JUNGLE_TEXT[calls[lane]])
        lines.append(job(ours[role], plan))
        briefs.append({"role": role, "id": ours[role], "against": theirs[role], "player": names.get(role, ""),
                       "lines": lines[:2] + lines[-1:] if len(lines) > 3 else lines})
    return briefs
