"""Turn comparable GRID drafts into post-draft macro recommendations."""

from dataclasses import dataclass

from draft_room.analysis.draft_strategy import (
    DIVE, HYPERCARRY, PEEL, POKE, SIDE_PRESSURE, composition_profile,
)
from draft_room.analysis.execution import game_plan
from draft_room.analysis.game_patterns import analyze_patterns, newest, newest_first, span_text
from draft_room.analysis.player_briefs import build_briefs
from draft_room.domain.champions import ENGAGE, FRONTLINE, ROLES

ARCHETYPES = {
    "Top": {"frontline": FRONTLINE, "dive": DIVE, "side-lane carry": SIDE_PRESSURE, "poke": POKE},
    "Jungle": {"engage": ENGAGE | DIVE, "frontline": FRONTLINE, "carry jungler": set(
        "Belveth Graves Karthus Kindred Lillia MasterYi Nidalee Shyvana Viego".split())},
    "Mid": {"control mage": set("Anivia AurelionSol Azir Cassiopeia Hwei Orianna Syndra Taliyah Veigar Viktor Ziggs".split()),
            "poke mage": POKE, "dive": DIVE, "assassin": set(
                "Ahri Akali Ekko Fizz Katarina Leblanc Qiyana Talon Zed".split())},
    "Bot": {"hypercarry": HYPERCARRY, "poke": POKE, "lane pressure": set(
        "Ashe Caitlyn Draven Jhin Kalista Lucian MissFortune Varus".split()),
        "mobile skirmisher": set("Ezreal Kaisa Lucian Samira Tristana Xayah Zeri".split())},
    "Support": {"engage": ENGAGE, "peel": PEEL, "poke": POKE, "enchanter": set(
        "Janna Karma Lulu Milio Nami Renata Seraphine Sona Soraka Taric Yuumi Zilean".split())},
}


@dataclass(frozen=True)
class Pattern:
    metric: str
    target: bool | int
    observation: str
    title: str
    action: str

    def observed(self, value):
        if isinstance(self.target, bool):
            return value is self.target
        return value >= self.target if self.target > 0 else value <= self.target


WIN_PATTERNS = (
    Pattern("firstDrake", True, "Secured first dragon", "Set up for first dragon",
            "Push mid and bot before resetting. Bring support and jungle into river together when the lanes can move."),
    Pattern("botJungleKill", True, "Jungler was credited with a bot-lane kill before 12:00", "Give bot an early jungle window",
            "Path toward bot when your duo can set up crowd control or a favorable wave. Reset together if the window closes."),
    Pattern("botKill", True, "Recorded a bot-lane kill before 12:00", "Play through the bot wave",
            "Build a wave your duo can crash, then use the reset to get vision and contest the next bot-side objective."),
    Pattern("topGold", 750, "Top and jungle led by at least 750 gold around 15:00", "Convert top-side pressure",
            "Let top push before entering the upper river. Spend the lead on vision, the next top-side objective, or a side-lane tower."),
    Pattern("botGold", 750, "Bot and support led by at least 750 gold around 15:00", "Move the bot lead into river",
            "Crash bot before the objective, reset on the same timer, and move the fed duo toward mid or dragon."),
    Pattern("towerKill", True, "Killed an enemy near a standing outer turret before 12:00", "Stack a wave before threatening a dive",
            "Bring the jungler on a stacked wave and check for enemy cover. Use the crash for plates or vision if the dive is unsafe."),
)

LOSS_PATTERNS = (
    Pattern("topGold", -750, "Top and jungle trailed by at least 750 gold around 15:00", "Cover top before the deficit grows",
            "Track the enemy jungler and have support or jungle cover top's crash or reset. Trade pressure elsewhere if top cannot safely move."),
    Pattern("botGold", -750, "Bot and support trailed by at least 750 gold around 15:00", "Protect the bot reset",
            "Cover the bot duo as they clear the wave and reset. Check river and the lane entrances before committing to the next wave."),
    Pattern("towerDeath", True, "Lost a player near a standing allied outer turret before 12:00", "Prepare early dive cover",
            "Ward the approach and call for cover when a large wave is coming in. Give up the wave if the enemy brings more players."),
    Pattern("botDeath", True, "Lost a player in bot lane before 12:00", "Stabilize bot before contesting river",
            "Track the enemy jungler's first route, keep a safe wave position, and coordinate the bot duo's first reset."),
    Pattern("firstDrake", False, "Conceded first dragon", "Plan the first dragon trade",
            "Set a reset timer for mid and bot. If neither lane can move, call a cross-map trade before the enemy starts dragon."),
)

OPPONENT_ACTIONS = {
    "firstDrake": ("Expect early dragon setup",
                   "Check river before their resets finish. Contest with lane priority or commit to a top-side trade."),
    "botJungleKill": ("Track their jungler toward bot",
                      "Ward the bot entrance before the first gank window. Keep the wave close if the jungler drops off vision."),
    "botKill": ("Respect their early bot pressure",
                "Protect the bot wave and first reset. Keep a route into river covered before your support leaves lane."),
    "topGold": ("Protect the top half",
                "Cover top's early crashes and contest upper river only when mid can move. Plan a bot-side trade if they overload top."),
    "botGold": ("Expect a bot-side snowball",
                "Match their bot resets and cover plates. Keep mid wave priority so they cannot move a fed duo into dragon for free."),
    "towerKill": ("Watch for an early dive",
                  "Track stacked waves and missing players. Hold vision around the lane entrances and get cover before the wave hits."),
}

CORES = ({"Bot", "Support"}, {"Mid", "Jungle"})


def season(patch):
    try:
        return int(str(patch).split(".")[0])
    except (TypeError, ValueError):
        return None


def comparable_drafts(archive, picks, plan, catalog, *, ordered=None):
    """Pass ordered (the archive newest first) to reuse one sort across calls.

    Drafts come from this season or the last one. Two-swap drafts must keep a core intact (bot duo or
    mid and jungle), since a draft with both cores changed plays differently.
    """
    current = {role: champion for champion, role in plan.items()}
    tiers = [[], [], []]
    current_picks = set(picks)
    rows = sorted(archive, key=newest, reverse=True) if ordered is None else ordered
    latest = next((value for row in rows if (value := season(row.get("patch"))) is not None), None)
    for row in rows:
        swaps = len(current_picks - set(row["picks"]))
        if swaps > 2:
            continue
        if latest is not None and (value := season(row.get("patch"))) is not None and value < latest - 1:
            continue
        changes = []
        if swaps:
            historical = row["roles"]
            if len(current) != len(ROLES) or len(historical) != len(ROLES):
                continue
            for role in ROLES:
                champ, past = current[role], historical[role]
                if champ == past:
                    continue
                archetype = next((name for name, pool in ARCHETYPES[role].items() if {champ, past} <= pool), None)
                if not archetype:
                    break
                changes.append({"role": role, "current": catalog.name(champ), "historical": catalog.name(past),
                                "archetype": archetype})
            else:
                changed = {change["role"] for change in changes}
                if len(changes) == swaps and (swaps < 2 or any(not core & changed for core in CORES)):
                    tiers[swaps].append((row, changes))
            continue
        if not current or not row.get("roles") or current == row["roles"]:
            tiers[0].append((row, changes))
    matches = tiers[0] + tiers[1]
    if len(matches) < 4:
        matches += tiers[2][:12 - len(matches)]
    return matches


def summarize(matches):
    return {"matches": len(matches), "wins": sum(row["win"] for row, _ in matches),
            "span": span_text([row for row, _ in matches]),
            "exact": sum(len(changes) == 0 for _, changes in matches),
            "oneSwap": sum(len(changes) == 1 for _, changes in matches),
            "twoSwaps": sum(len(changes) == 2 for _, changes in matches)}


def evidence_card(primary, comparison, pattern, group, opposing):
    covered = [entry for entry in primary if pattern.metric in entry[0]["metrics"]]
    hits = [(row, changes) for row, changes in covered if pattern.observed(row["metrics"][pattern.metric])]
    if not hits:
        return None
    counter = [row["metrics"][pattern.metric] for row, _ in comparison if pattern.metric in row["metrics"]]
    opposite_hits = sum(pattern.observed(value) for value in counter)
    rate = len(hits) / len(covered)
    difference = rate - opposite_hits / len(counter) if counter else rate
    if len(covered) >= 3 and len(counter) >= 3 and difference < .15:
        return None
    repeated = len(covered) >= 3 and len(hits) >= 2 and rate >= .60
    row, changes = hits[0]
    title, action = OPPONENT_ACTIONS[pattern.metric] if opposing else (pattern.title, pattern.action)
    if not repeated:
        action = "Replay example only. Check the wave, vision and rotations before drawing a conclusion."
    main_count = f"{len(hits)}/{len(covered)} {group}"
    counter_label = "losses" if group.endswith("wins") else "wins"
    other_count = f" · {opposite_hits}/{len(counter)} {counter_label}" if counter else ""
    item = {"title": title, "action": action, "metric": pattern.metric, "observation": pattern.observation,
            # Wins and losses also differ in team strength and patch; these are associations, not causes.
            "correlational": True,
            "evidence": main_count + other_count, "repeated": repeated,
            "example": {"game": row["game"], "team": row["team"], "opponent": row["opponent"],
                        "day": row["day"], "patch": row["patch"], "changes": changes,
                        "at": row["metrics"].get(pattern.metric + "At")}}
    return (repeated, difference, len(hits), -len(changes)), item


def recommendations(primary, comparison, patterns, group, *, opposing=False):
    candidates = [entry for pattern in patterns if (entry := evidence_card(primary, comparison, pattern,
                                                                            group, opposing))]
    candidates.sort(key=lambda entry: entry[0], reverse=True)
    repeated = {}
    for _, item in candidates:
        if item["repeated"]:
            metric = item["metric"]
            repeated.setdefault("botKill" if metric == "botJungleKill" else metric, item)
    return list(repeated.values())[:2] or [item for _, item in candidates[:1]]


# Reference-game metrics that speak about one of our lanes.
LANE_OF_METRIC = {"topGold": "Top", "botGold": "Bot", "botKill": "Bot", "botDeath": "Bot", "botJungleKill": "Bot"}


def reconcile(patterns, wins, losses):
    """Flag reference cards that contradict a lane verdict with more direct evidence."""
    if not patterns:
        return
    lanes = {card["lane"]: card for card in patterns["lanes"] if card.get("planEligible")}
    for items, contradicts in ((wins, "disadvantage"), (losses, "advantage")):
        for item in items:
            card = lanes.get(LANE_OF_METRIC.get(item["metric"]))
            if card and card["verdict"] == contradicts:
                item["conflict"] = (f"The {card['label'].lower()} matchup ({card['games']} direct games) points the "
                                    "other way and has more direct evidence.")


def analyze_macro(archive, ours, opponents, our_plan, their_plan, catalog, source, teams=("", ""), side=None,
                  alone=None):
    ordered = newest_first(archive) if archive else []
    own = comparable_drafts(archive or [], ours, our_plan, catalog, ordered=ordered)
    rival = comparable_drafts(archive or [], opponents, their_plan, catalog, ordered=ordered)
    wins = [entry for entry in own if entry[0]["win"]]
    losses = [entry for entry in own if not entry[0]["win"]]
    rival_wins = [entry for entry in rival if entry[0]["win"]]
    rival_losses = [entry for entry in rival if not entry[0]["win"]]
    patterns = analyze_patterns(archive, our_plan, their_plan, catalog, teams, side, alone) if archive else None
    win_cards = recommendations(wins, losses, WIN_PATTERNS, "wins")
    loss_cards = recommendations(losses, wins, LOSS_PATTERNS, "losses")
    reconcile(patterns, win_cards, loss_cards)
    composition = game_plan(ours, opponents, our_plan, their_plan, catalog)
    return {"source": "grid" if archive is not None else "missing",
            "briefs": build_briefs(patterns, composition["title"], our_plan, their_plan, catalog),
            "ours": summarize(own), "opponent": summarize(rival),
            "wins": win_cards,
            "losses": loss_cards,
            "warnings": recommendations(rival_wins or rival, rival_losses if rival_wins else [], WIN_PATTERNS,
                                        "opponent wins" if rival_wins else "opponent games", opposing=True),
            "composition": composition,
            "profiles": {"ours": composition_profile(ours), "opponent": composition_profile(opponents)},
            "patterns": patterns}
