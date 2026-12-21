"""A coach's preferred team plan for one game, and how far each pick builds it.

Each plan lists the pieces `composition.evaluate` looks for before it names that plan. A pick earns preference
points for the open pieces it fills, so the engine leans toward the plan without ignoring the rest of the draft.
Core pieces define the plan; supporting pieces come from broad groups (most tanks, most wave clear) and earn less,
so a plan's defining champions get the larger lift.
"""
from draft_room.analysis.composition import ACCESS, CLEAR, DPS, FOLLOW, FRONT, GUARD, HYPERCARRY, POKE, SIDE, START
from draft_room.domain.state import COMPOSITION_PLANS

# Rank points for a core piece, a supporting piece, each further piece one pick fills, and the most one pick can
# earn. The coach chose the plan, so a core piece outweighs most of the draft forecast: in the scored shortlist
# about .5 separates the top card from the fifth and about 1.0 from the ninth.
FIRST, SUPPORTING, FURTHER, CAP = 1.0, .5, .25, 1.25
CORE, SUPPORT = True, False
TEAM_SIZE = 5


def apart(team, first, second):
    """`second` is present on a champion other than the one covering `first` (or at all, before `first` is)."""
    owners = team & first
    return any((team & second) - {cid} for cid in owners) if owners else bool(team & second)


NEEDS = {
    "Protect the carry": (
        ("a scaling carry", CORE, lambda team: bool(team & HYPERCARRY)),
        ("a protector for the carry", CORE, lambda team: apart(team, HYPERCARRY, GUARD)),
        ("frontline or a second protector", SUPPORT, lambda team: bool(team & FRONT) or len(team & GUARD) >= 2),
    ),
    "Coordinated dive": (
        ("an engage starter", CORE, lambda team: bool(team & START)),
        ("a diver", CORE, lambda team: bool(team & ACCESS)),
        ("a second diver", CORE, lambda team: len(team & ACCESS) >= 2),
    ),
    "Siege and zone": (
        ("a poke champion", CORE, lambda team: bool(team & POKE)),
        ("a second poke champion", CORE, lambda team: len(team & POKE) >= 2),
        ("frontline, peel or wave clear", SUPPORT, lambda team: bool(team & (GUARD | FRONT | CLEAR))),
    ),
    "Side-lane pressure": (
        ("a side-lane threat", CORE, lambda team: bool(team & SIDE)),
        ("wave clear for mid", SUPPORT, lambda team: apart(team, SIDE, CLEAR)),
    ),
    "Front to back": (
        ("frontline", CORE, lambda team: bool(team & FRONT)),
        ("sustained damage behind it", SUPPORT, lambda team: apart(team, FRONT, DPS)),
    ),
    "Catch and convert": (
        ("a catch starter", CORE, lambda team: bool(team & START)),
        ("follow-up damage", SUPPORT, lambda team: apart(team, START, FOLLOW)),
    ),
}
assert set(NEEDS) == set(COMPOSITION_PLANS)

# Champions that break each plan when the opponent has them. A ban that removes one earns THREAT points, so ban
# recommendations clear the way for the plan; the opponent-priority ranking still decides which threat is worth it.
THREAT, THREAT_CAP = .6, .75
# Burst assassins the composition groups leave out: the engine's dive group is built around team engage.
ASSASSIN = set("Akali Briar Diana Ekko Elise Evelynn Fizz Kassadin Katarina Kayn Khazix Leblanc Naafiri Nocturne "
               "Pyke Qiyana Rengar Shaco Talon Viego Zed".split())
REACH = ACCESS | ASSASSIN
THREATS = {
    "Protect the carry": (("a diver or assassin that reaches the carry", REACH),
                          ("hard engage that locks down the carry", START)),
    "Coordinated dive": (("peel or disengage that stops the dive", GUARD),),
    "Siege and zone": (("hard engage that collapses on the siege", START),
                       ("a diver or assassin that skips past the poke", REACH)),
    "Side-lane pressure": (("a duelist that holds the side lane", SIDE),
                           ("hard engage that forces a fight while split", START)),
    "Front to back": (("long-range poke that chips before the fight", POKE),
                      ("a diver or assassin that skips the frontline", REACH)),
    "Catch and convert": (("peel that saves a caught target", GUARD),),
}
assert set(THREATS) == set(COMPOSITION_PLANS)


def threats(plan, cid):
    """The ways `cid` in the opponent's hands breaks `plan`, in plan order."""
    return [label for label, group in THREATS[plan] if cid in group]


def threat_points(pieces):
    """THREAT for the first way a ban protects the plan, a little more when it covers two."""
    return round(min(THREAT_CAP, THREAT + .15 * (len(pieces) - 1)), 3) if pieces else 0.0


def threat_labels(plan):
    return [label for label, _ in THREATS[plan]]


def protects(plan, pieces):
    return f"Clears the way for {plan}: removes {' and '.join(pieces)}."


def open_needs(plan, team):
    team = frozenset(team)
    return [label for label, _, met in NEEDS[plan] if not met(team)]


def filled(plan, team, cid):
    """The open pieces of `plan` that adding `cid` to `team` fills, in plan order."""
    after = open_needs(plan, {*team, cid})
    return [label for label in open_needs(plan, team) if label not in after]


def points(plan, pieces):
    """A core piece earns FIRST and a supporting piece SUPPORTING; each further piece adds FURTHER, up to CAP."""
    if not pieces:
        return 0.0
    lead = FIRST if set(pieces) & core_needs(plan) else SUPPORTING
    return round(min(CAP, lead + FURTHER * (len(pieces) - 1)), 3)


def core_needs(plan):
    return {label for label, kind, _ in NEEDS[plan] if kind is CORE}


def needs_by_weight(plan, team):
    """Open pieces, core ones first, each in plan order."""
    core = core_needs(plan)
    return sorted(open_needs(plan, team), key=lambda label: label not in core)


def status(plan, team):
    """The plan's pieces for the panel: which the current picks cover, and whether enough picks remain."""
    if not plan:
        return None
    team = frozenset(team)
    missing = open_needs(plan, team)
    left = TEAM_SIZE - len(team)
    return {"plan": plan, "needs": [{"label": label, "met": label not in missing} for label, _, _ in NEEDS[plan]],
            "complete": not missing, "picksLeft": left, "reachable": len(missing) <= left,
            "threats": threat_labels(plan)}


def describe(plan, pieces):
    return f"Builds {plan}: adds {' and '.join(pieces)}."


def off_plan(plan, team, cid):
    """A trade-off line when picking `cid` leaves too few picks to finish the plan, else ''."""
    after = {*team, cid}
    missing = open_needs(plan, after)
    left = TEAM_SIZE - len(after)
    if not missing or len(missing) <= left or filled(plan, team, cid):
        return ""
    picks = f"{left} pick{'s' if left != 1 else ''} left" if left else "no picks left"
    return f"Leaves {plan} short: still needs {' and '.join(missing)} with {picks}."
