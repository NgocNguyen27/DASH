"""Lane, jungle, roam, vision and objective patterns for a locked draft."""

from collections import Counter, OrderedDict, defaultdict
from statistics import mean, median
from threading import Lock

from draft_room.domain.champions import ROLES

MIN_GAMES = 3
RECENT = 12
EARLY_GANK = 180
FARM_FIRST = 300
HIGH_ROAM = .2
# A lane verdict needs this many direct games before it can drive the plan or the headline.
PLAN_GAMES = 5
# Small lane samples are pulled toward the champions' usual lane results, as if this many games agreed.
PRIOR_GAMES = 8
LANE_GROUPS = (
    {"lane": "Top", "label": "Top lane", "gold": ("Top",), "tiers": (("Top", "Jungle"), ("Top",)),
     "tier_labels": ("same top matchup and junglers", "same top matchup"), "scale": 350},
    {"lane": "Mid", "label": "Mid / jungle", "gold": ("Mid", "Jungle"), "tiers": (("Mid", "Jungle"), ("Mid",)),
     "tier_labels": ("same mid/jungle 2v2", "same mid matchup"), "scale": 500},
    {"lane": "Bot", "label": "Bot duo", "gold": ("Bot",), "tiers": (("Bot", "Support"), ("Bot",)),
     "tier_labels": ("same bot duos", "same bot carry matchup"), "scale": 500},
)
LANE_ACTIONS = {
    ("Top", "advantage"): "If top can build a crash, cover the push and check mid priority before entering top river.",
    ("Top", "disadvantage"): "Ward for the bounce. If a dive is building, arrange cover or let {ours} back off.",
    ("Top", "even"): "Track both junglers and the next wave before committing to a long trade.",
    ("Mid", "advantage"): "If mid can push and jungle is in range, move together to establish river vision.",
    ("Mid", "disadvantage"): "Ward river entrances and skip contested scuttles without mid priority.",
    ("Mid", "even"): "Sync the first push with jungle pathing. Reset if the opposing support moves first.",
    ("Bot", "advantage"): "If bot crashes safely, check mid push and enemy jungle before moving support to river.",
    ("Bot", "disadvantage"): "Keep support available for the incoming wave. Call for cover only if a dive develops.",
    ("Bot", "even"): "Use the first reset and nearby lane priority to decide whether to contest dragon.",
}
OBJECTIVE_SIDE = {"Top": "void grubs and herald", "Mid": "both river scuttles", "Bot": "the first dragon"}


def clock(seconds):
    seconds = int(seconds)
    return f"{seconds // 60}:{seconds % 60:02d}"


def percent(value):
    return f"{round(100 * value)}%"


def signed(value):
    value = round(value)
    return f"{'+' if value > 0 else '−' if value < 0 else ''}{abs(value):,}"


def same_team(row, name):
    return bool(name) and row["team"].casefold() == name.casefold()


def paired_rows(archive):
    """Join both rows of each game so a row can read its opponent's roles and profile."""
    games = defaultdict(list)
    for row in archive:
        if row.get("profile") and len(row.get("roles") or {}) == len(ROLES):
            games[row["game"]].append(row)
    pairs = []
    for rows in games.values():
        if len(rows) == 2:
            pairs += [(rows[0], rows[1]), (rows[1], rows[0])]
    return pairs


def newest(row):
    return row["day"], row["game"]


class Pairs(list):
    """Paired rows that memoize each team's rows, in pair order and newest first. Treat as read-only."""
    def __init__(self, pairs):
        super().__init__(pairs)
        self.teams, self.recent = {}, {}


def team_rows(pairs, team, *, recent=False):
    """A team's rows in pair order, or newest first. The sort is stable, so filtering afterwards is equivalent."""
    if not team:
        return []
    if not isinstance(pairs, Pairs):
        rows = [row for row, _ in pairs if same_team(row, team)]
        return sorted(rows, key=newest, reverse=True) if recent else rows
    # Idempotent writes: concurrent requests may both fill a key with equal lists.
    key = team.casefold()
    if key not in pairs.teams:
        pairs.teams[key] = [row for row, _ in pairs if same_team(row, team)]
    if recent and key not in pairs.recent:
        pairs.recent[key] = sorted(pairs.teams[key], key=newest, reverse=True)
    return (pairs.recent if recent else pairs.teams)[key]


_VIEWS, _VIEWS_LOCK, _VIEWS_SIZE = OrderedDict(), Lock(), 4


def archive_view(archive):
    """Pairs and baselines for an archive, computed once per archive object.

    The server loads one archive for its lifetime. Entries hold a reference so the id cannot be reused,
    and are rebuilt if the length changes. Callers must not mutate the archive rows or the returned values.
    """
    with _VIEWS_LOCK:
        entry = _VIEWS.get(id(archive))
        if entry and entry[0] is archive and entry[1] == len(archive):
            _VIEWS.move_to_end(id(archive))
            return entry[2]
    pairs = Pairs(paired_rows(archive))
    view = {"pairs": pairs, "base": baselines(pairs) if pairs else None}
    with _VIEWS_LOCK:
        _VIEWS[id(archive)] = (archive, len(archive), view)
        _VIEWS.move_to_end(id(archive))
        while len(_VIEWS) > _VIEWS_SIZE:
            _VIEWS.popitem(last=False)
    return view


def newest_first(archive):
    """All archive rows, newest first, sorted once per archive object."""
    view = archive_view(archive)
    if "newest" not in view:
        view["newest"] = sorted(archive, key=newest, reverse=True)
    return view["newest"]


def confidence(games):
    """How much weight a card's sample deserves, shown as a chip next to its scope."""
    return "strong" if games >= 20 else "moderate" if games >= 8 else "weak"


def lane_value(row, lane, key):
    return row["profile"]["lanes"].get(lane, {}).get(key)


def share(rows, test):
    values = [test(row) for row in rows]
    values = [value for value in values if value is not None]
    return (sum(values) / len(values), sum(values), len(values)) if values else (None, 0, 0)


def lane_stats(matches, group):
    lane = group["lane"]
    stats = {"games": len(matches), "wins": sum(row["win"] for row, _ in matches)}
    for key in ("gold10", "gold15"):
        values = [sum(lane_value(row, part, key) for part in group["gold"]) for row, _ in matches
                  if all(lane_value(row, part, key) is not None for part in group["gold"])]
        if len(values) >= MIN_GAMES:
            stats[key] = mean(values)
            stats[key + "Ahead"] = (sum(value > 0 for value in values), len(values))
    for key in ("kills", "deaths", "dive", "dived", "firstTurret"):
        rate, hits, total = share([row for row, _ in matches], lambda row: (
            None if lane_value(row, lane, key) is None else bool(lane_value(row, lane, key))))
        if total:
            stats[key] = (rate, hits, total)
    for key in ("visits", "enemyVisits"):
        values = [lane_value(row, lane, key) for row, _ in matches if lane_value(row, lane, key) is not None]
        if values:
            stats[key] = mean(values)
    return stats


def baselines(pairs):
    result = {}
    for group in LANE_GROUPS:
        result[group["lane"]] = lane_stats(pairs, group)
    jungle = [row["profile"]["jungle"] for row, _ in pairs if "jungle" in row["profile"]]
    support = [row["profile"]["support"] for row, _ in pairs if "support" in row["profile"]]
    vision = [row["profile"]["vision"] for row, _ in pairs if "vision" in row["profile"]]
    result["jungle"] = jungle_summary(jungle) if jungle else {}
    result["roam"] = mean(row["roam"] for row in support) if support else 0
    result["vision"] = vision_summary(vision) if vision else {}
    return result


def verdict(stats, scale):
    gold = stats.get("gold15")
    ahead = stats.get("gold15Ahead")
    if gold is None and stats.get("gold10") is not None:
        gold, ahead = stats["gold10"] * 1.5, stats["gold10Ahead"]
    if gold is None:
        return "unknown", 0
    edge = max(-3.0, min(3.0, gold / scale))
    rate = ahead[0] / ahead[1] if ahead else .5
    if edge >= 1 and rate >= .55:
        return "advantage", edge
    if edge <= -1 and rate <= .45:
        return "disadvantage", edge
    return "even", edge


def lane_patterns(stats, base, lane, ours, theirs):
    """Notes from matched games. They describe whichever teams played these champions, not us."""
    notes = []
    gold = stats.get("gold15")
    if gold is not None:
        ahead, total = stats["gold15Ahead"]
        notes.append(f"Ahead at 15:00 in {ahead}/{total} games · average {signed(gold)} gold")
    elif stats.get("gold10") is not None:
        ahead, total = stats["gold10Ahead"]
        notes.append(f"Ahead at 10:00 in {ahead}/{total} games · average {signed(stats['gold10'])} gold")
    for key, text in (("dive", "{ours} dove the {lane} outer turret before 12:00"),
                      ("dived", "{theirs} dove the {ours} side's {lane} outer turret before 12:00"),
                      ("kills", "{ours} got a {lane} lane kill before 12:00"),
                      ("deaths", "{ours} gave up a {lane} lane kill before 12:00")):
        if key not in stats:
            continue
        rate, hits, total = stats[key]
        league = base.get(key, (0, 0, 0))[0] or 0
        if hits >= 2 and rate >= max(.3, league + .15):
            notes.append(f"{text.format(lane=lane.lower(), ours=ours, theirs=theirs)} in {hits}/{total} games "
                         f"(league {percent(league)})")
    for key, who in (("visits", f"The {ours} side's jungler"), ("enemyVisits", f"The {theirs} side's jungler")):
        value, league = stats.get(key), base.get(key)
        if value is not None and league and value >= max(1, 1.5 * league):
            notes.append(f"{who} showed up {lane.lower()} {value:.1f} times before 10:00 (league {league:.1f})")
    if "firstTurret" in stats:
        rate, hits, total = stats["firstTurret"]
        if total >= MIN_GAMES and (rate >= .65 or rate <= .35):
            side = ours if rate >= .65 else theirs
            count = hits if rate >= .65 else total - hits
            notes.append(f"{side} took the {lane.lower()} outer turret first in {count}/{total} games")
    return notes


def champion_lane(pairs, role, champion, group):
    rows = [(row, enemy) for row, enemy in pairs if row["roles"][role] == champion]
    stats = lane_stats(rows, group)
    return stats if stats.get("gold15") is not None and stats["gold15Ahead"][1] >= 5 else None


def shrunk(stats, prior_gold, games=PRIOR_GAMES):
    """Pull a small matchup sample toward the champions' usual lane result before judging it."""
    result = dict(stats)
    for key, scale in (("gold15", 1.0), ("gold10", 1 / 1.5)):
        if stats.get(key) is None:
            continue
        ahead, total = stats[key + "Ahead"]
        result[key] = (total * stats[key] + games * prior_gold * scale) / (total + games)
        result[key + "Ahead"] = (ahead + games * .5, total + games)
    return result


def lane_matchup(pairs, base, group, ours, theirs, catalog):
    lane = group["lane"]
    tiers = []
    for roles, label in zip(group["tiers"], group["tier_labels"]):
        matches = [(row, enemy) for row, enemy in pairs
                   if all(row["roles"][role] == ours.get(role) and enemy["roles"][role] == theirs.get(role)
                          for role in roles)]
        tiers.append((matches, label))
    chosen_index = next((index for index, (m, _) in enumerate(tiers) if len(m) >= MIN_GAMES), None)
    chosen = tiers[chosen_index] if chosen_index is not None else None

    def lineup(side, roles):
        return " + ".join(catalog.name(side[role]) for role in roles if side.get(role))

    # Name only the roles the evidence actually matched.
    roles = group["tiers"][chosen_index] if chosen else group["tiers"][-1]
    card = {"lane": lane, "label": group["label"], "ours": lineup(ours, roles), "theirs": lineup(theirs, roles)}
    primary = group["tiers"][-1][0]
    solo = {**group, "gold": (primary,), "scale": 350 if primary == "Mid" else group["scale"]}
    own = champion_lane(pairs, primary, ours.get(primary), solo)
    rival_stats = champion_lane(pairs, primary, theirs.get(primary), solo)
    if chosen:
        matches, label = chosen
        card["laneOnly"] = chosen_index > 0
        if lane == "Mid" and label == group["tier_labels"][-1]:
            group = {**group, "gold": ("Mid",), "scale": 350}
        stats = lane_stats(matches, group)
        card["scope"] = f"{len(matches)} games · {label}"
        card["source"] = "matchup"
        if len(tiers[0][0]) and label != group["tier_labels"][0]:
            card["scope"] += f" ({len(tiers[0][0])} with {group['tier_labels'][0]})"
        example = max(matches, key=lambda entry: (entry[0]["day"], entry[0]["game"]))[0]
        card["example"] = {"game": example["game"], "team": example["team"], "opponent": example["opponent"],
                           "day": example["day"], "patch": example["patch"], "matchScope": label, "changes": []}
    else:
        sparse = max(tiers, key=lambda entry: len(entry[0]))[0]
        if not (own and rival_stats):
            card.update(verdict="unknown", edge=0, scope="Not enough lane data for these champions",
                        source="none", notes=[], games=len(sparse), action="")
            return card
        group = solo
        stats = {"games": own["games"] + rival_stats["games"],
                 "gold15": (own["gold15"] - rival_stats["gold15"]) / 2,
                 "gold15Ahead": (own["gold15Ahead"][0] + rival_stats["gold15Ahead"][1]
                                 - rival_stats["gold15Ahead"][0], own["gold15Ahead"][1] + rival_stats["gold15Ahead"][1])}
        card["scope"] = (f"Champion lane profiles · {catalog.name(ours[primary])} {own['games']} games, "
                         f"{catalog.name(theirs[primary])} {rival_stats['games']} games")
        if sparse:
            card["scope"] += f" · {len(sparse)} direct matchup game{'s' if len(sparse) != 1 else ''}"
        card["source"] = "champion"
    if lane == "Mid" and group["gold"] == ("Mid",):
        card.update(label="Mid lane", ours=catalog.name(ours["Mid"]), theirs=catalog.name(theirs["Mid"]))
    judged = stats
    if card["source"] == "matchup":
        prior = (own["gold15"] - rival_stats["gold15"]) / 2 if own and rival_stats else 0.0
        judged = shrunk(stats, prior)
    label, edge = verdict(judged, group["scale"])
    # Under PLAN_GAMES direct games a lean is noise (right 10 of 24 times in the 2026 replay): call it even.
    few = card["source"] == "matchup" and stats["games"] < PLAN_GAMES and label in ("advantage", "disadvantage")
    if few:
        label = "even"
    notes = ([f"Only {stats['games']} direct games: too few to call this lane"] if few else []) + (
        lane_patterns(stats, base[lane], lane, card["ours"], card["theirs"]) if card["source"] == "matchup" else [
        f"Projected {signed(stats['gold15'])} gold at 15:00 from each champion's usual lane result"])
    if judged is not stats and judged.get("gold15") is not None and stats["games"] < 20 \
            and abs(judged["gold15"] - stats["gold15"]) >= 50:
        notes.append(f"Sample-adjusted estimate {signed(judged['gold15'])} gold at 15:00, "
                     "weighted toward each champion's usual lane result")
    card.update(verdict=label, edge=round(edge, 2), games=stats["games"], notes=notes,
                confidence=confidence(stats["games"]),
                action=LANE_ACTIONS[lane, "even" if label == "unknown" else label].format(
                    ours=catalog.name(ours.get(group["tiers"][-1][0]))))
    if label == "unknown":
        card["action"] = "Insufficient gold observations. Confirm the wave state before allocating resources."
    elif card["source"] == "champion":
        card["action"] = "Different opponents in these samples. Confirm the matchup before planning jungle cover."
    elif lane == "Mid" and group["gold"] == ("Mid",):
        card["action"] = "Mid-only evidence. Check both junglers and mid push before contesting river."
    elif lane == "Bot" and len(tiers[0][0]) < MIN_GAMES:
        card["action"] = "Support matchups vary. Check the actual duo's push before committing."
        card["scope"] += " · combined gold with varying supports"
    # Lane-only matchups (no matching jungler or support) count too; their scope says what was matched.
    card["planEligible"] = card["source"] == "matchup" and label != "unknown" and stats["games"] >= PLAN_GAMES
    if card["source"] == "matchup":
        card["wins"] = stats["wins"]
        if card["planEligible"] and "dive" in stats and stats["dive"][1] >= 2 and stats["dive"][0] >= .3 and label != "disadvantage":
            card["action"] += " This matchup often gets an early dive, so stack a wave before you commit."
        if card["planEligible"] and "dived" in stats and stats["dived"][1] >= 2 and stats["dived"][0] >= .3:
            card["action"] += " Expect an early dive: keep the wave near your turret when their jungler is missing."
    return card


def jungle_summary(rows):
    lanes = Counter(row.get("firstLane") for row in rows if row.get("firstLane"))
    times = [row["firstLaneAt"] for row in rows if "firstLaneAt" in row]
    styles = Counter("unknown" if "firstLaneAt" not in row else
                     "early" if row["firstLaneAt"] <= EARLY_GANK else
                     "late" if row["firstLaneAt"] > FARM_FIRST else "standard" for row in rows)
    starts = Counter(row["start"] for row in rows if row.get("start"))
    invades = [row["invade"] for row in rows if "invade" in row]
    scuttles = Counter(row["scuttle"] for row in rows if row.get("scuttle"))
    return {"games": len(rows), "lanes": lanes, "firstAt": median(times) if times else None,
            "styles": styles, "starts": starts, "invade": mean(invades) if invades else 0,
            "visits": {lane: mean(row["visits"][lane] for row in rows) for lane in ("Top", "Mid", "Bot")},
            "scuttles": scuttles}


def scoped(pairs, team, filters, extractor):
    """Prefer the team's own games with these champions, then all teams, then the team in general."""
    def collect(rows):
        return [value for row in rows if (value := extractor(row)) is not None]

    with_team = [row for row in team_rows(pairs, team) if filters(row)]
    any_team = [row for row, _ in pairs if filters(row)]
    for rows, label in ((with_team, "team"), (any_team, "champion")):
        if len(values := collect(rows)) >= MIN_GAMES:
            return values, label
    recent = team_rows(pairs, team, recent=True)[:RECENT]
    values = collect(recent)
    return (values, "recent") if len(values) >= MIN_GAMES else ([], None)


def scope_text(label, team, champion, games):
    return {"team": f"{team} on {champion} · {games} games", "champion": f"All teams on {champion} · {games} games",
            "recent": f"{team} recent games, any champion · {games} games"}[label]


def route_forecast(rows, league):
    """Shrink small samples toward the archive, including undetected visits."""
    counts = Counter(row.get("firstLane") for row in rows)
    prior = league.get("lanes", {})
    weight = 12 if league.get("games") else 0
    scores = {lane: (counts[lane] + weight * prior.get(lane, 0) / max(1, league.get("games", 0)))
              / (len(rows) + weight) for lane in ("Top", "Mid", "Bot")}
    best, second = sorted(scores, key=scores.get, reverse=True)[:2]
    # Most junglers show mid first, so a lane counts only when it beats the league share for that lane.
    league_share = prior.get(best, 0) / max(1, league.get("games", 0))
    confident = (counts[best] >= 3 and scores[best] - scores[second] >= .15
                 and scores[best] - league_share >= .2)
    return best if confident else None, scores


def jungle_card(pairs, base, team, champion, catalog, *, opposing):
    rows, label = scoped(pairs, team, lambda row: row["roles"]["Jungle"] == champion,
                         lambda row: row["profile"].get("jungle"))
    name = catalog.name(champion)
    if not rows:
        return None
    summary, league = jungle_summary(rows), base.get("jungle") or {}
    games = summary["games"]
    evidence = []
    style, count = summary["styles"].most_common(1)[0]
    if count * 2 <= games:
        style = "mixed"
    style_text = {"early": "Early lane presence", "standard": "First visit at 3–5 min",
                  "late": "Late lane presence", "mixed": "Mixed timings",
                  "unknown": "Limited visit evidence"}[style]
    for key, label_time in (("early", "By 3:00"), ("standard", "After 3:00 through 5:00"),
                            ("late", "After 5:00"), ("unknown", "No visit detected by 10:00")):
        if hits := summary["styles"][key]:
            evidence.append(f"{label_time} in {hits}/{games} games")
    first_lane, scores = route_forecast(rows, league)
    if summary["lanes"]:
        lane, hits = summary["lanes"].most_common(1)[0]
        times = [r["firstLaneAt"] for r in rows if r.get("firstLane") == lane and "firstLaneAt" in r]
        timing = f", median first appearance {clock(median(times))}" if times else ""
        league_lanes = league.get("lanes", {})
        league_share = league_lanes.get(lane, 0) / max(1, league.get("games", 0)) if league_lanes else None
        baseline = f" (league {percent(league_share)})" if league_share is not None else ""
        evidence.append(f"First lane visited: {lane} in {hits}/{games} games{baseline}{timing}")
        evidence.append("Adjusted first visit estimates · " + " · ".join(
            f"{key} {percent(scores[key])}" for key in sorted(scores, key=scores.get, reverse=True))
            + " · remainder covers undetected visits")
    if summary["starts"]:
        side, hits = summary["starts"].most_common(1)[0]
        if hits / games >= .6:
            evidence.append(f"Starts the clear on the {side} side in {hits}/{games} games")
    if summary["invade"] >= .3:
        evidence.append(f"Entered the enemy jungle before 1:30 in {percent(summary['invade'])} of games")
    visits = summary["visits"]
    focus = max(visits, key=lambda lane: visits[lane] / max(league.get("visits", {}).get(lane, 1), .1))
    league_visits = league.get("visits", {}).get(focus)
    if league_visits and visits[focus] >= 1.25 * league_visits:
        evidence.append(f"Most attention on {focus}: {visits[focus]:.1f} visits before 10:00 (league {league_visits:.1f})")
    if summary["scuttles"]:
        side, hits = summary["scuttles"].most_common(1)[0]
        if hits / games >= .6:
            evidence.append(f"Took the {side} scuttle first in {hits}/{games} games")
    title = f"Track their {name}: {style_text.lower()}" if opposing else f"Our {name} route: {style_text.lower()}"
    if opposing:
        action = (f"Watch {first_lane.lower()} first, but confirm the route before committing."
                  if first_lane else "No lane stands out from the league norm for their first visit. Check the "
                  "start and river wards before trading.")
        if style == "early":
            action += " Place defensive vision before 3:00."
        if summary["invade"] >= .3:
            action += " Cover jungle entrances at level one."
    else:
        action = "Check wave positions and enemy start before choosing the first cover or gank."
        if first_lane:
            action += f" Consider {first_lane.lower()} only if the wave allows it."
    return {"title": title, "action": action, "evidence": evidence, "tone": "enemy" if opposing else "info",
            "scope": scope_text(label, team, name, games), "firstLane": first_lane,
            "games": games, "confidence": confidence(games),
            "start": summary["starts"].most_common(1)[0][0] if summary["starts"] else None,
            "map": {"kind": "jungle", "side": "theirs" if opposing else "ours", "firstLane": first_lane,
                    "start": summary["starts"].most_common(1)[0][0] if summary["starts"] else None}}


def roam_card(pairs, base, team, support, bot, catalog, bot_verdict, *, opposing):
    if opposing:
        rows, label = scoped(pairs, team, lambda row: row["roles"]["Support"] == support,
                             lambda row: row["profile"].get("support"))
    else:
        duo = [(row, enemy) for row, enemy in pairs
               if row["roles"]["Support"] == support and row["roles"]["Bot"] == bot and "support" in row["profile"]]
        label = "duo"
        if len(duo) < MIN_GAMES:
            duo = [(row, enemy) for row, enemy in pairs
                   if row["roles"]["Support"] == support and "support" in row["profile"]]
            label = "champion"
        if len(duo) < MIN_GAMES:
            return None
        rows = [row["profile"]["support"] for row, _ in duo]
    if not rows:
        return None
    name, carry = catalog.name(support), catalog.name(bot)
    roam = mean(row["roam"] for row in rows)
    league = base.get("roam") or 0
    roamers = sum(row["roam"] >= HIGH_ROAM for row in rows)
    mid, top = mean(row["roamMid"] for row in rows), mean(row["roamTop"] for row in rows)
    target = "mid" if mid >= top else "the top side"
    first = [row["firstRoamAt"] for row in rows if "firstRoamAt" in row]
    evidence = [f"Away from the bot laner {percent(roam)} of 2:30–10:00 (league {percent(league)})",
                f"Roamed heavily (20%+ of the window) in {roamers}/{len(rows)} games"
                + (f", mostly toward {target}" if roamers else "")]
    if first:
        evidence.append(f"Median first roam at {clock(median(first))}")
    # Where the card sits on the game plan map.
    roam_place = {"kind": "roam", "side": "theirs" if opposing else "ours", "to": "Mid" if mid >= top else "Top"}
    if opposing:
        heavy = roam >= max(HIGH_ROAM, 1.25 * league)
        title = f"Their {name} {'roams often' if heavy else 'stays in lane'}"
        action = (f"When {name} leaves bot, ping {target} and push bot for plates. Keep a ward on the "
                  "bot-side river entrance so mid sees the roam coming." if heavy else
                  f"Expect constant 2v2 pressure from {name}. Don't send our support away unless bot has "
                  "priority and the wave is crashed.")
        scope = scope_text(label, team, name, len(rows))
        return {"title": title, "action": action, "evidence": evidence, "tone": "enemy", "scope": scope,
                "games": len(rows), "confidence": confidence(len(rows)), "heavy": heavy,
                "map": roam_place if heavy else {"kind": "lane", "lane": "Bot", "side": "theirs"}}
    gold = [lane_value(row, "Bot", "gold10") for (row, _), entry in zip(duo, rows)
            if entry["roam"] >= HIGH_ROAM and lane_value(row, "Bot", "gold10") is not None]
    if gold:
        evidence.append(f"Bot lane at 10:00 in high-roam games: {signed(mean(gold))} gold over {len(gold)} games")
    tested = len(gold) >= 2
    held = tested and mean(gold) >= -250
    # The measured gold in high-roam games decides; a known bot matchup only adds to it. An unknown matchup
    # (the usual case) no longer turns a lane that held into "bot falls behind".
    friendly = bot_verdict != "disadvantage" and (held if tested else bot_verdict == "advantage")
    scope = (f"{carry} + {name} · {len(rows)} games" if label == "duo"
             else f"All teams on {name} · {len(rows)} games")
    sample = {"games": len(rows), "confidence": confidence(len(rows))}
    if friendly:
        return {"title": f"{name} can roam", "tone": "gain", "scope": scope, "evidence": evidence, "map": roam_place,
                **sample,
                "action": f"After crashing the bot wave, move {name} toward {target}. {carry} holds the next "
                          "wave under turret and resets on the same timer."}
    reason = ("the bot matchup is unfavourable" if bot_verdict == "disadvantage"
              else f"bot fell behind when the support left ({signed(mean(gold))} gold at 10:00)" if tested
              else "pro teams rarely roam with this duo, so the lane hasn't been tested without support")
    return {"title": f"Keep {name} with {carry}", "tone": "risk", "scope": scope, "evidence": evidence, **sample,
            "map": {"kind": "lane", "lane": "Bot", "side": "ours"},
            "action": f"Roam only after a crashed wave and a reset, because {reason}. Let the jungler cover the "
                      "other lanes instead."}


def vision_summary(rows):
    result = {"games": len(rows)}
    for key in ("score", "controlWards", "supportWards"):
        values = [row[key] for row in rows if key in row]
        if values:
            result[key] = mean(values)
    diffs = [row["score"] - row["enemyScore"] for row in rows if "score" in row and "enemyScore" in row]
    if diffs:
        result["lead"] = mean(diffs)
        result["ahead"] = (sum(value > 0 for value in diffs), len(diffs))
    trinkets = Counter(row.get("jungleTrinket") for row in rows if row.get("jungleTrinket"))
    if trinkets:
        result["jungleWard"] = trinkets.get("Stealth Ward", 0) / sum(trinkets.values())
    return result


def recent_rows(pairs, team, keep=lambda row: True):
    return [row for row in team_rows(pairs, team, recent=True) if keep(row)][:RECENT]


def vision_cards(pairs, base, team, *, opposing):
    rows = [row["profile"]["vision"] for row in recent_rows(pairs, team, lambda row: "vision" in row["profile"])]
    if len(rows) < MIN_GAMES:
        return []
    summary, league = vision_summary(rows), base.get("vision") or {}
    scored = [row["profile"]["vision"] for row in recent_rows(
        pairs, team, lambda row: "enemyScore" in row["profile"].get("vision", {}))]
    if len(scored) >= MIN_GAMES:
        summary.update({key: value for key, value in vision_summary(scored).items() if key in ("lead", "ahead", "score")})
    else:
        summary.pop("lead", None)
    who = "They" if opposing else "We"
    scope = f"{team} · last {len(rows)} games"
    cards = []
    # Lines that show nothing unusual are folded into one card instead of a card each.
    usual = []
    wards, league_wards = summary.get("controlWards"), league.get("controlWards")
    if wards is not None and league_wards:
        heavy = wards >= 1.12 * league_wards
        light = wards <= .88 * league_wards
        evidence = [f"{wards:.1f} Control Wards by 15:00 (league {league_wards:.1f})"]
        if summary.get("supportWards") is not None:
            evidence.append(f"Support buys {summary['supportWards']:.1f} of them "
                            f"(league {league.get('supportWards', 0):.1f})")
        if not (heavy or light):
            usual += evidence
        elif opposing:
            title = "Heavy Control Ward buyers" if heavy else "Light on Control Wards"
            action = ("Expect river and pit vision to be denied. Sweep with Oracle Lens 60–90 seconds before "
                      "objectives and bring a Control Ward of your own." if heavy else
                      "Deep wards in their jungle will survive longer. Use them to track their jungler and "
                      "punish face-checks." if light else
                      "Match their vision timings: place objective vision a minute before spawn and clear "
                      "their river wards on the way in.")
        else:
            title = "Our Control Ward habit"
            action = ("Our vision investment is high. Use it to set up the side you want to play around."
                      if heavy else "We buy fewer Control Wards than most teams. Budget one per back for "
                      "the jungler and support before objectives.")
        if heavy or light:
            cards.append({"title": title, "action": action, "evidence": evidence, "scope": scope,
                          "tone": "enemy" if opposing else "info"})
    if summary.get("lead") is not None:
        ahead, total = summary["ahead"]
        lead = summary["lead"]
        rate = ahead / total if total else .5
        evidence = [f"Vision score at 15:00 {signed(lead)} versus opponents · ahead in {ahead}/{total} games",
                    f"Team vision score {summary.get('score', 0):.0f} (league {league.get('score', 0):.0f})"]
        # A steady lead counts even when the average gap is small: ahead in 10/12 games is not "even".
        leads = lead >= 8 or (total >= 6 and rate >= .75 and lead > 0)
        trails = lead <= -8 or (total >= 6 and rate <= .25 and lead < 0)
        if not (leads or trails):
            usual += evidence
        elif opposing:
            title = "They usually win the vision war" if leads else "They usually trail on vision"
            action = ("Set objective vision early and clear their wards with sweepers before you group."
                      if leads else "Contest with deep wards. They rarely see flanks coming.")
            cards.append({"title": title, "action": action, "evidence": evidence, "scope": scope, "tone": "enemy"})
        else:
            title = f"{who} {'lead' if leads else 'trail'} on vision"
            action = ("Keep the support and jungle trinket timers synced so vision stays up around the next "
                      "objective." if leads else "Send support and jungle 60 seconds before the next objective "
                      "so our vision is up first.")
            cards.append({"title": title, "action": action, "evidence": evidence, "scope": scope, "tone": "info"})
    if opposing and summary.get("jungleWard") is not None and league.get("jungleWard") is not None:
        if summary["jungleWard"] >= max(.25, 2 * league["jungleWard"]):
            cards.append({"title": "Their jungler keeps the Stealth Ward trinket", "scope": scope, "tone": "enemy",
                          "evidence": [f"{percent(summary['jungleWard'])} of games (league "
                                       f"{percent(league['jungleWard'])})"],
                          "action": "They place more of their own wards and sweep less. Our deep wards "
                                    "and Control Wards in river are likelier to survive."})
    if usual:
        cards.append({"title": f"{'Their' if opposing else 'Our'} vision: nothing unusual", "evidence": usual,
                      "scope": scope, "tone": "enemy" if opposing else "info", "quiet": True,
                      "action": "Vision habits are close to the league, so the first team to set up around the "
                                "objective usually controls it. Send support and jungle 60 seconds early."})
    for card in cards:
        card["map"] = {"kind": "vision", "side": "theirs" if opposing else "ours", "spot": "river"}
        card.update(games=len(rows), confidence=confidence(len(rows)))
    return cards


# Pits for objective cards on the game plan map. Grubs and Herald share the top-side pit.
OBJECTIVE_PITS = {"first dragon": "dragon", "first void grubs": "baron", "first Rift Herald": "baron"}


def objective_card(pairs, team, *, opposing):
    rows = recent_rows(pairs, team)
    if len(rows) < MIN_GAMES:
        return None
    evidence, priorities = [], []
    for key, label, source in (("firstDrake", "first dragon", "metrics"), ("grub", "first void grubs", "objectives"),
                               ("herald", "first Rift Herald", "objectives")):
        hits = [(row["metrics"] if source == "metrics" else row["profile"]["objectives"]).get(key) for row in rows]
        times = [(row["metrics"] if source == "metrics" else row["profile"]["objectives"]).get(key + "At")
                 for row in rows]
        known = [hit for hit in hits if hit is not None]
        if len(known) >= MIN_GAMES:
            rate = sum(known) / len(known)
            won = [time for hit, time in zip(hits, times) if hit and time]
            timing = f", median {clock(median(won))}" if won else ""
            evidence.append(f"Took the {label} in {sum(known)}/{len(known)} games{timing}")
            priorities.append((rate, label))
    took = [row["profile"]["objectives"].get("firstTurretLane") for row in rows
            if row["profile"]["objectives"].get("firstTurret")]
    if took:
        lane, hits = Counter(took).most_common(1)[0]
        evidence.append(f"Took the first turret in {len(took)}/{len(rows)} games, most often {lane} ({hits})")
    if not evidence:
        return None
    rate, label = max(priorities) if priorities else (0, "")
    who = "Their" if opposing else "Our"
    if rate >= .6:
        title = f"{who} frequent capture: {label}"
        action = f"Check nearby wave priority and resets before contesting the {label}. Captures alone do not show intent."
    else:
        title = f"{who} objective results"
        action = "Track nearby lane push and jungle position before choosing the first setup."
    place = {"kind": "objective", "side": "theirs" if opposing else "ours",
             "objective": OBJECTIVE_PITS.get(label), "lane": Counter(took).most_common(1)[0][0] if took else None}
    return {"title": title, "action": action, "evidence": evidence, "scope": f"{team} · last {len(rows)} games",
            "tone": "enemy" if opposing else "info", "map": place, "games": len(rows),
            "confidence": confidence(len(rows)), "frequent": rate >= .6}


def analyze_patterns(archive, our_plan, their_plan, catalog, teams):
    """Return lane cards and plan cards built from the macro scouting archive."""
    view = archive_view(archive) if archive else {"pairs": None}
    pairs, base = view["pairs"], view.get("base")
    if not pairs:
        return None
    ours = {role: cid for cid, role in our_plan.items()}
    theirs = {role: cid for cid, role in their_plan.items()}
    if len(ours) != len(ROLES) or len(theirs) != len(ROLES):
        return None
    team, opponent = teams
    lanes = [lane_matchup(pairs, base, group, ours, theirs, catalog) for group in LANE_GROUPS]
    by_lane = {card["lane"]: card for card in lanes}
    known = [card for card in lanes if card.get("planEligible")]
    focus = max((card for card in known if card["verdict"] == "advantage"), key=lambda card: card["edge"],
                default=None)
    weak = min((card for card in known if card["verdict"] == "disadvantage"), key=lambda card: card["edge"],
               default=None)
    plan, counter, vision = [], [], []

    def sample(card):
        return {"games": card["games"], "confidence": card["confidence"]}

    if focus:
        plan.append({"title": f"Possible focus: play around {focus['label'].lower()}", "tone": "gain",
                     "map": {"kind": "lane", "lane": focus["lane"], "side": "ours"},
                     "action": focus["action"], "evidence": focus["notes"][:2], **sample(focus),
                     "scope": f"{focus['ours']} vs {focus['theirs']} · {focus['scope']}"})
    if weak:
        plan.append({"title": f"Protect {weak['label'].lower()}", "tone": "risk", "action": weak["action"],
                     "map": {"kind": "lane", "lane": weak["lane"], "side": "ours"}, **sample(weak),
                     "evidence": weak["notes"][:2], "scope": f"{weak['ours']} vs {weak['theirs']} · {weak['scope']}"})
        counter.append({"title": f"Potential pressure: {weak['label'].lower()}", "tone": "enemy",
                        "map": {"kind": "lane", "lane": weak["lane"], "side": "theirs"}, **sample(weak),
                        "action": f"If they commit to {weak['lane'].lower()}, check {OBJECTIVE_SIDE[weak['lane']]}. "
                                  "Trade across the map only with nearby priority.",
                        "evidence": weak["notes"][:2], "scope": weak["scope"]})
    our_jungle = jungle_card(pairs, base, team, ours["Jungle"], catalog, opposing=False)
    our_roam = their_roam = None
    their_jungle = jungle_card(pairs, base, opponent, theirs["Jungle"], catalog, opposing=True)
    if our_jungle:
        if focus and their_jungle and their_jungle["firstLane"] == focus["lane"]:
            our_jungle["action"] += " Both sides may meet there. Check lane priority before contesting."
        plan.append(our_jungle)
    if their_jungle:
        counter.append(their_jungle)
    bot_verdict = by_lane["Bot"]["verdict"] if by_lane["Bot"].get("planEligible") else "unknown"
    if card := roam_card(pairs, base, team, ours["Support"], ours["Bot"], catalog, bot_verdict, opposing=False):
        plan.append(card)
        our_roam = card
    if card := roam_card(pairs, base, opponent, theirs["Support"], theirs["Bot"], catalog, bot_verdict,
                         opposing=True):
        counter.append(card)
        their_roam = card
    vision += vision_cards(pairs, base, opponent, opposing=True)
    if card := objective_card(pairs, opponent, opposing=True):
        vision.append(card)
    vision += vision_cards(pairs, base, team, opposing=False)
    if card := objective_card(pairs, team, opposing=False):
        vision.append(card)
    lean = max(known, key=lambda card: card["edge"], default=None)
    headline = (f"Consider playing around {focus['label'].lower()}: {focus['ours']} vs {focus['theirs']}" if focus else
                f"Protect {weak['label'].lower()}: {weak['ours']} vs {weak['theirs']}" if weak else
                f"Lean on {lean['label'].lower()}: {lean['ours']} vs {lean['theirs']} has a slight edge"
                if lean and lean["edge"] >= .5 else None)
    # Up to three short calls for the coaching room, each from measured GRID evidence (never kit rules).
    # The headline itself is shown above them, with its own sample chip.
    calls = []
    if their_jungle and their_jungle["firstLane"]:
        calls.append({"text": f"Their {catalog.name(theirs['Jungle'])} usually shows "
                              f"{their_jungle['firstLane'].lower()} first: ward that side before 3:00",
                      "games": their_jungle["games"], "confidence": their_jungle["confidence"]})
    if their_roam and their_roam.get("heavy"):
        calls.append({"text": f"Their {catalog.name(theirs['Support'])} roams often: keep a ward on the "
                              "bot-side river and push bot when it leaves",
                      "games": their_roam["games"], "confidence": their_roam["confidence"]})
    if our_roam:
        calls.append({"text": our_roam["title"], "games": our_roam["games"], "confidence": our_roam["confidence"]})
    return {"lanes": lanes, "plan": plan, "counter": counter, "vision": vision, "headline": headline,
            "headlineSample": ({"games": (focus or weak or lean)["games"], "confidence": (focus or weak or lean)["confidence"]}
                               if headline else None),
            "calls": calls[:3]}
