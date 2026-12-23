"""Translate composition evidence into pre-match decisions and contingencies."""
from draft_room.analysis.composition import (ACCESS, CLEAR, DPS, FOLLOW, FRONT, GUARD, HYPERCARRY,
                                              INCOME, MARKSMEN, POKE, SIDE, START, evaluate)

STRENGTH = {
    "follow": "The engage has a second champion ready to follow it.",
    "protect": "A scaling carry has someone to protect them.",
    "siege": "Several long-range champions can hold an entrance.",
    "split": "One champion can push a side lane while another clears mid.",
    "dive": "Two or more champions can reach the backline together.",
    "front": "A front line buys time for steady damage.",
    "antiDive": "A defensive cooldown can stop a dive.",
}

RISK = {
    "exposed": "Their dive can reach our carry. Ward the second entrance and wait for the first gap closer before stepping up.",
    "disengage": "They can interrupt the dive twice. Draw out one defensive cooldown and save a second entry.",
    "outranged": "They outrange us at the choke. Enter from a side wave or trade the objective before taking poke.",
    "economy": "Several carries need income. Assign the safest wave to one carry and decide who can move first.",
    "tanks": "Long fights into their frontline look difficult. Pressure a side wave or isolate a rotation first.",
    "waves": "Mid clear is limited. Reset early and avoid splitting up while a wave reaches our tower.",
    "isolated": "The opener may outrun the damage. Agree on a follow-up range before starting.",
    "initiative": "We lack a clear start or disengage. Set vision first and let them enter our space.",
    "armor": "They can stack armor. Avoid extended fights into their frontline without penetration.",
    "resist": "They can stack magic resistance. Avoid spending the full rotation on their tank.",
    "dualDuty": "One champion must both start and peel. Keep the defensive cooldown for the enemy entry.",
}

# Each call includes a setup, a trigger to abandon it, and the other side's answer.
CALLS = {
    "Protect the carry": (
        "Let {carry} take the safe mid wave. Keep {guard} in range and turn on the first diver together.",
        "If protection is down, give up the entrance and regroup on the next wave.",
        "Pressure {carry} from two angles. Force {guard} to spend protection before committing the second threat."),
    "Coordinated dive": (
        "Push mid and sweep a flank. Let {start} call one target and send {follow} on the same timing.",
        "If the flank is spotted or follow-up is late, cancel the entry and take the next wave.",
        "Ward the flank before {start} disappears. Separate the first entry from {follow} and hold peel for the second."),
    "Siege and zone": (
        "Push mid before the reset. Give {poke} room to chip the entrance before starting the objective.",
        "If they arrive first, clear the next wave and change angles instead of walking through a choke.",
        "Arrive before {poke} sets up. Screen the entrance and threaten a flank before taking repeated poke."),
    "Side-lane pressure": (
        "Have {side} push a side wave as {clear} clears mid. Move into river only after a defender shows.",
        "If the mid group cannot hold safely, pull {side} back and reset together.",
        "Track {side} and force the mid wave into {clear} before the side wave reaches the tower."),
    "Front to back": (
        "Keep {damage} behind {front}. Hit the closest safe target and keep a retreat route through mid.",
        "If {front} is separated, kite back to the next wave and avoid chasing into fog.",
        "Move {front} away from {damage} with a second angle. Avoid a prolonged fight through the frontline."),
    "Catch and convert": (
        "Sweep one entrance after pushing mid. Have {start} catch an isolated opponent once {follow} is in range.",
        "If they move as five, leave the choke and collect a safe side wave.",
        "Move in pairs through vision. Track {start} before sending anyone to collect a side wave."),
    "Wave control": (
        "Use the next mid crash to reset together. Check both river entrances before choosing a fight.",
        "If mid cannot move first, shorten the rotation and trade a safe wave or tower instead.",
        "Contest their reset timing with an earlier mid push. Track missing players before entering river."),
}


def projected_read(ours, theirs):
    read = evaluate(frozenset(ours), frozenset(theirs))
    return {"plan": read.plan, "strength": STRENGTH[read.strengths[0]] if read.strengths else "",
            "risk": RISK[read.risks[0]] if read.risks else "", "locks": len(ours) + len(theirs)}


# How each draft score factor reads in words, for the side it favors.
FACTOR_WORDS = {
    "Player comfort": "Player records on these champions",
    "Champion form": "Recent results of these champions",
    "Patch form": "Results of these champions on this patch",
    "Known pairings": "Known champion pairings",
    "Team familiarity": "How often the team plays these champions",
    "Targeted bans": "Bans on the other team's usual picks",
    "Composition": "Role, engage and damage coverage",
}


def score_strengths(score):
    """The largest draft score factors in words, as (ours, theirs). Factors describe the projected final
    draft, so they wait until it is the real one."""
    ours, theirs = [], []
    for driver in score["drivers"] if score and not score["projected"] else []:
        if words := FACTOR_WORDS.get(driver["label"]):
            (ours if driver["points"] > 0 else theirs).append(f"{words} favor this team.")
    return ours, theirs


def assignments(picks, catalog, roles):
    def pair(first, second, preferred):
        pairs = ((a, b) for a in picks if a in first for b in picks if b in second and a != b)
        return min(pairs, key=lambda p: (roles.get(p[1]) != preferred, p), default=(None, None))

    def label(cid):
        name = catalog.name(cid)
        return f"{name} ({roles[cid].lower()})" if roles.get(cid) else name

    result = {}
    preferred = {"start": "Mid", "carry": "Support", "side": "Mid", "front": "Bot"}
    for keys, first, second in ((("start", "follow"), START, FOLLOW), (("carry", "guard"), HYPERCARRY, GUARD),
                                (("side", "clear"), SIDE, CLEAR), (("front", "damage"), FRONT, DPS)):
        a, b = pair(first, second, preferred[keys[0]])
        if a:
            result.update(zip(keys, (label(a), label(b))))
    result["poke"] = " and ".join(label(c) for c in picks if c in POKE)
    return result


def game_plan(ours, theirs, our_roles, their_roles, catalog):
    a, b = frozenset(ours), frozenset(theirs)
    own, enemy = evaluate(a, b), evaluate(b, a)
    names = assignments(ours, catalog, our_roles)
    setup, reset, _ = CALLS[own.plan]
    watch = CALLS[enemy.plan][2].format(**assignments(theirs, catalog, their_roles))
    risks = [RISK[key] for key in own.risks]
    if "economy" in own.risks:
        risks.append("Competing farm needs · " + ", ".join(catalog.name(c) for c in ours if c in INCOME))
    if "exposed" in own.risks:
        risks.append("Protect " + ", ".join(catalog.name(c) for c in ours if c in MARKSMEN)
                     + " against " + ", ".join(catalog.name(c) for c in theirs if c in ACCESS))
    coordination = len(own.risks)
    if own.plan in ("Coordinated dive", "Side-lane pressure"):
        coordination += 1
        risks.append("Confirm the flank and arrival timing before the first entry." if own.plan == "Coordinated dive"
                     else "Call off the side push if the four mid cannot retreat together.")
    return {"title": own.plan, "plan": setup.format(**names), "fallback": reset.format(**names),
            "watch": watch, "enemyTitle": enemy.plan, "risks": risks,
            "strengths": [STRENGTH[key] for key in own.strengths],
            "enemyStrengths": [STRENGTH[key] for key in enemy.strengths],
            "execution": "High" if coordination >= 2 else "Moderate" if coordination else "Lower"}
