"""Opponent-aware composition heuristics shared by draft search and the locked game plan."""
from dataclasses import dataclass
from functools import lru_cache

from draft_room.analysis.draft_strategy import DIVE, HYPERCARRY, PEEL, POKE, SIDE_PRESSURE, WAVE_CLEAR
from draft_room.domain.champions import FRONTLINE, MAGIC

# These are capabilities to discuss in rehearsal. Builds and player proficiency can change them.
START = set("Alistar Amumu Ashe Bard Blitzcrank Camille Gragas Hecarim JarvanIV Leona Lissandra Malphite Maokai Nautilus Neeko Nocturne Ornn Rakan Rell Sejuani Skarner Thresh Vi Wukong Zac".split())
ACCESS = DIVE | set("Ambessa Aurora Hecarim Irelia LeeSin Naafiri Pantheon Renekton Sylas XinZhao Yone".split())
FOLLOW = ACCESS | set("Ahri Annie Aurora Azir Cassiopeia Corki Ezreal Hwei Jhin Kennen MissFortune Neeko Orianna Rumble Syndra Taliyah Varus Viktor Yasuo Ziggs".split())
GUARD = PEEL | set("Azir KSante Maokai Morgana Ornn Seraphine Taliyah".split())
CLEAR = WAVE_CLEAR | set("Ahri Aurora Corki Jayce Jinx Lux Mel Ryze Seraphine Smolder Syndra Varus Ziggs".split())
DPS = HYPERCARRY | set("Ashe Azir Belveth Caitlyn Cassiopeia Draven Gwen Jax Kaisa Kalista Kindred Lucian Ryze Sivir Smolder Tristana Varus Xayah Yone".split())
AP_DAMAGE = MAGIC - set("Ivern Janna Karma Lulu Milio Nami Soraka Yuumi Zilean".split())
PHYSICAL = (DPS - AP_DAMAGE) | set("Aatrox Ambessa Corki Ezreal Graves Jayce Jhin MissFortune Naafiri Pantheon Renekton XinZhao".split())
INCOME = HYPERCARRY | set("AurelionSol Azir Belveth Fiora Gangplank Graves Gwen Jax Kassadin Kayle Kindred Smolder".split())
FRONT = FRONTLINE | {"XinZhao", "Renekton", "Trundle", "Volibear"}
SIDE = SIDE_PRESSURE | {"Gwen", "Yone"}
MARKSMEN = HYPERCARRY | set("Ashe Caitlyn Draven Jhin MissFortune Smolder Varus".split())


@dataclass(frozen=True)
class Read:
    plan: str
    strengths: tuple
    risks: tuple
    value: float


@lru_cache(maxsize=16384)
def evaluate(team, rival):
    """Both arguments are frozensets. Missing tools matter most after the fifth lock."""
    starts, divers, guards = team & START, team & ACCESS, team & GUARD
    damage, poke, clear = team & DPS, team & POKE, team & CLEAR
    front, carries = team & FRONT, team & HYPERCARRY
    # A single champion cannot engage and be its own follow-up or protect itself.
    follow = any((team & FOLLOW) - {cid} for cid in starts)
    protected = any(guards - {cid} for cid in carries)
    split = any(clear - {cid} for cid in team & SIDE)
    siege = len(poke) >= 2 and (guards or front or clear)
    dive = len(divers) >= 2 and starts and follow
    if protected and (front or len(guards) >= 2):
        plan = "Protect the carry"
    elif dive and (not siege or len(rival & GUARD) < 2):
        plan = "Coordinated dive"
    elif siege:
        plan = "Siege and zone"
    elif split:
        plan = "Side-lane pressure"
    elif front and damage:
        plan = "Front to back"
    elif starts and follow:
        plan = "Catch and convert"
    else:
        plan = "Wave control"

    positives, negatives = [], []
    def credit(key, amount):
        positives.append((key, amount))

    def risk(key, amount):
        negatives.append((key, amount))

    if starts and follow:
        credit("follow", .38)
    if protected:
        credit("protect", .45)
    if siege:
        credit("siege", .36)
    if split:
        credit("split", .32)
    if dive:
        credit("dive", .28)
    if any(damage - {cid} for cid in front):
        credit("front", .32)
    if len(rival & ACCESS) >= 2 and team & MARKSMEN:
        if guards:
            credit("antiDive", .42)
        else:
            risk("exposed", .65)
    if dive and len(rival & GUARD) >= 2:
        risk("disengage", .48)
    if len(rival & POKE) >= 2 and not (starts or poke or team & SIDE):
        risk("outranged", .48)
    if len(team & INCOME) >= 3:
        risk("economy", .50)
    if len(team) >= 4:
        if len(rival & FRONT) >= 2 and not damage:
            risk("tanks", .55)
        if not clear and (rival & SIDE or len(rival & POKE) >= 2):
            risk("waves", .4)
        if starts and not follow:
            risk("isolated", .4)
        if not (starts or guards or split or siege):
            risk("initiative", .45)
    if len(team) == 5:
        if len(team & PHYSICAL) >= 3 and not team & AP_DAMAGE and rival & FRONT:
            risk("armor", .38)
        if len(team & AP_DAMAGE) >= 3 and not team & PHYSICAL and rival & FRONT:
            risk("resist", .38)
        if len(starts) == 1 and starts == guards and rival & ACCESS:
            risk("dualDuty", .36)
    positives.sort(key=lambda item: -item[1])
    negatives.sort(key=lambda item: -item[1])
    # Diminish overlapping strengths and avoid treating one missing tag as a veto.
    value = sum(v for _, v in positives[:3]) - sum(v for _, v in negatives[:3])
    return Read(plan, tuple(k for k, _ in positives), tuple(k for k, _ in negatives), value)


def edge(ours, theirs):
    a, b = frozenset(ours), frozenset(theirs)
    confidence = (0., .10, .22, .45, .75, 1.)[min(len(a), len(b))]
    return confidence * (evaluate(a, b).value - evaluate(b, a).value)
