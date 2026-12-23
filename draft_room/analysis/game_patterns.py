"""Lane, jungle, roam, vision and objective patterns for a locked draft."""

from collections import Counter, OrderedDict, defaultdict
from datetime import date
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
# Older games count less: a game this many days older than the newest archive game counts half.
HALF_LIFE_DAYS = 240
# Mid uses a one-year half-life, which preserved the baseline verdict accuracy in the 2026 replay.
MID_HALF_LIFE_DAYS = 365
# Scoped samples prefer games from the last year when there are enough of them.
RECENT_DAYS = 365
# Objective rates on a map side are pulled toward the league rate for that side, as if this many games agreed.
SIDE_PRIOR_GAMES = 6
OBJECTIVE_KEYS = (("firstDrake", "first dragon", "metrics"), ("grub", "first void grubs", "objectives"),
                  ("herald", "first Rift Herald", "objectives"))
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
# An even lane still leans when its adjusted gold reaches this share of a clear edge and the ahead count agrees.
# Checked on earlier-games-only replays in draft_room.backtests.lane_verdicts.
LEAN_EDGE = .5
LEAN_ACTIONS = {
    "ahead": "Slight edge on record. Take the push when it is free, but don't spend early jungle time forcing it.",
    "behind": "Slightly behind on record. Give up a wave rather than a kill, and plan cover for the first dive window.",
}
# How much a record of holding without jungle help counts toward leaving a lane alone, in lane edge units.
HOLDS_ALONE = .6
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


def days_between(older, newer):
    try:
        return (date.fromisoformat(newer) - date.fromisoformat(older)).days
    except (TypeError, ValueError):
        return 0


def age_weight(day, newest_day, half_life):
    return .5 ** (max(0, days_between(day, newest_day)) / half_life) if newest_day else 1.0


def span_text(rows):
    """Date range and patch count of a sample, so an 18-month, 11-patch sample is visible as such."""
    days = sorted(row["day"] for row in rows if row.get("day"))
    if not days:
        return ""
    patches = {row.get("patch") for row in rows if row.get("patch")}
    first, last = days[0][:7], days[-1][:7]
    period = first if first == last else f"{first} to {last}"
    return f"{period} · {len(patches)} patch{'es' if len(patches) != 1 else ''}"


def other_side(side):
    return {"blue": "red", "red": "blue"}.get(side)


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
    result["newest"] = max((row["day"] for row, _ in pairs if row.get("day")), default=None)
    rates = defaultdict(lambda: defaultdict(list))
    for row, _ in pairs:
        for key, _, source in OBJECTIVE_KEYS:
            value = objective_value(row, key, source)
            if value is not None:
                rates[row.get("side")][key].append(value)
                rates["any"][key].append(value)
    result["objectives"] = {side: {key: mean(values) for key, values in keys.items()} for side, keys in rates.items()}
    result["early"] = early_baselines(pairs)
    return result


def objective_value(row, key, source):
    return (row["metrics"] if source == "metrics" else row["profile"].get("objectives", {})).get(key)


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


def lean_of(label, edge, ahead_share):
    """Which side an even lane leans to, or None when the evidence really is level."""
    if label != "even" or abs(edge) < LEAN_EDGE:
        return None
    if edge > 0:
        return "ahead" if ahead_share is None or ahead_share >= .55 else None
    return "behind" if ahead_share is None or ahead_share <= .45 else None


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


def recency_weighted(stats, matches, group, newest_day):
    """Gold at 15:00 with older games counting less; the ahead count becomes an effective sample size."""
    half_life = MID_HALF_LIFE_DAYS if group["lane"] == "Mid" else HALF_LIFE_DAYS
    values = [(sum(lane_value(row, part, "gold15") for part in group["gold"]),
               age_weight(row.get("day"), newest_day, half_life))
              for row, _ in matches if all(lane_value(row, part, "gold15") is not None for part in group["gold"])]
    if len(values) < MIN_GAMES or not newest_day:
        return stats
    total = sum(weight for _, weight in values)
    effective = total ** 2 / sum(weight * weight for _, weight in values)
    ahead = sum(weight for value, weight in values if value > 0) / total
    return {**stats, "gold15": sum(value * weight for value, weight in values) / total,
            "gold15Ahead": (ahead * effective, effective)}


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
        judged = shrunk(recency_weighted(stats, matches, group, base.get("newest")), prior)
        if span := span_text([row for row, _ in matches]):
            card["scope"] += f" · {span}"
    label, edge = verdict(judged, group["scale"])
    # Under PLAN_GAMES direct games a lean is noise (right 10 of 24 times in the 2026 replay): call it even.
    few = card["source"] == "matchup" and stats["games"] < PLAN_GAMES and label in ("advantage", "disadvantage")
    if few:
        label = "even"
        card["thin"] = True
    notes = ([f"Only {stats['games']} direct games: too few to call this lane"] if few else []) + (
        lane_patterns(stats, base[lane], lane, card["ours"], card["theirs"]) if card["source"] == "matchup" else [
        f"Projected {signed(stats['gold15'])} gold at 15:00 from each champion's usual lane result"])
    if judged is not stats and judged.get("gold15") is not None and stats["games"] < 20 \
            and abs(judged["gold15"] - stats["gold15"]) >= 50:
        notes.append(f"Sample-adjusted estimate {signed(judged['gold15'])} gold at 15:00, "
                     "weighted toward each champion's usual lane result")
    ahead = judged.get("gold15Ahead") or judged.get("gold10Ahead")
    card["aheadShare"] = round(ahead[0] / ahead[1], 3) if ahead and ahead[1] else None
    card["lean"] = lean_of(label, edge, card["aheadShare"]) if (
        card["source"] == "matchup" and stats["games"] >= PLAN_GAMES) else None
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
    if card["lean"]:
        card["action"] = LEAN_ACTIONS[card["lean"]] + (
            " " + card["action"] if card["laneOnly"] and lane != "Top" else "")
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
            "visitGames": len(times), "styles": styles, "starts": starts, "invade": mean(invades) if invades else 0,
            "visits": {lane: mean(row["visits"][lane] for row in rows) for lane in ("Top", "Mid", "Bot")},
            "scuttles": scuttles}


def scoped(pairs, team, filters, extractor, newest_day=None):
    """Prefer the team's own games with these champions, then all teams, then the team in general.

    Within each scope, games from the last year are used when there are enough of them.
    Returns (values, label, rows) with the rows the values came from.
    """
    def collect(rows):
        kept = [(row, value) for row in rows if (value := extractor(row)) is not None]
        fresh = [(row, value) for row, value in kept
                 if newest_day and days_between(row.get("day"), newest_day) <= RECENT_DAYS]
        return fresh if len(fresh) >= MIN_GAMES else kept

    with_team = [row for row in team_rows(pairs, team) if filters(row)]
    any_team = [row for row, _ in pairs if filters(row)]
    for rows, label in ((with_team, "team"), (any_team, "champion")):
        if len(kept := collect(rows)) >= MIN_GAMES:
            return [value for _, value in kept], label, [row for row, _ in kept]
    recent = [(row, value) for row in team_rows(pairs, team, recent=True)[:RECENT]
              if (value := extractor(row)) is not None]
    if len(recent) >= MIN_GAMES:
        return [value for _, value in recent], "recent", [row for row, _ in recent]
    return [], None, []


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


def roster(pairs, team):
    """Player names per role from the team's newest game that recorded them."""
    for row in team_rows(pairs, team, recent=True):
        players = row.get("players") or {}
        names = {role: name for role, info in players.items() if isinstance(info, dict)
                 and isinstance(raw := info.get("name"), str) and (name := raw.strip())}
        if names:
            return names
    return {}


def named(champion_name, player):
    return f"{champion_name} ({player})" if player else champion_name


def gank_summary(rows):
    """First-gank lane and timing from the stricter gank detection, when the data build provides it."""
    with_ganks = [row for row in rows if "ganks" in row]
    if not with_ganks:
        return None
    firsts = [row["ganks"][0] for row in with_ganks if row["ganks"]]
    detected = len(firsts)
    lane = None
    at = None
    if detected >= MIN_GAMES:
        leader, hits = Counter(gank["lane"] for gank in firsts).most_common(1)[0]
        lane = leader if hits * 2 > detected else None
        at = median(gank["at"] for gank in firsts)
    return {"games": len(with_ganks), "detected": detected, "lane": lane, "at": at,
            "kills": sum(gank["result"] == "kill" for gank in firsts),
            "deaths": sum(gank["result"] == "death" for gank in firsts)}


def jungle_timing_lines(card):
    lines = []
    if card["firstAt"] is not None:
        lines.append(f"First lane visit detected in {card['visitGames']}/{card['games']} games, "
                     f"median {clock(card['firstAt'])}")
    else:
        lines.append(f"First lane visit detected in 0/{card['games']} games")
    if ganks := card["ganks"]:
        line = f"First gank detected in {ganks['detected']}/{ganks['games']} games"
        if card["gankAt"] is not None:
            line += f", median {clock(card['gankAt'])}"
            if card["gankLane"]:
                line += f" ({card['gankLane']} most often)"
        lines.append(line)
    return lines


def jungle_card(pairs, base, team, champion, catalog, *, opposing, player=None):
    rows, label, sources = scoped(pairs, team, lambda row: row["roles"]["Jungle"] == champion,
                                  lambda row: row["profile"].get("jungle"), base.get("newest"))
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
    ganks = gank_summary(rows)
    gank_at, gank_lane = (ganks["at"], ganks["lane"]) if ganks else (None, None)
    if gank_lane:
        first_lane = None
    first_at = summary["firstAt"]
    timings = {"firstAt": first_at, "visitGames": summary["visitGames"], "games": games,
               "gankAt": gank_at, "gankLane": gank_lane, "ganks": ganks}
    evidence.extend(jungle_timing_lines(timings))
    if ganks and ganks["detected"]:
        evidence.append(f"First gank ended in a kill {ganks['kills']}/{ganks['detected']}, "
                        f"a death {ganks['deaths']}/{ganks['detected']}")
    start = observed_start = None
    if summary["starts"]:
        side, hits = summary["starts"].most_common(1)[0]
        observed_start = side
        if hits / games >= .6:
            start = side
            evidence.append(f"Starts the clear on the {side} side in {hits}/{games} games")
    clears = [row["clear"]["level4At"] for row in rows if (row.get("clear") or {}).get("level4At")]
    level_four = median(clears) if clears else None
    if level_four is not None:
        evidence.append(f"Level 4 at a median {clock(level_four)} over {len(clears)} games")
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
    shown = named(name, player)
    title = f"Track their {shown}: {style_text.lower()}" if opposing else f"Our {shown} route: {style_text.lower()}"
    ward_call = None
    if opposing:
        times = [at for at in (first_at, gank_at) if at is not None]
        if times:
            ward_by = clock(max(0, min(times) - 30))
            ward_call = (f"Ward the {first_lane.lower()}-side river entrance by {ward_by}."
                         if first_lane else f"Have river vision on both sides by {ward_by}.")
            action = ward_call
            if first_lane:
                action += f" Keep the {first_lane.lower()} wave close until the jungler shows."
            if gank_lane:
                action += f" Watch {gank_lane.lower()} for their first gank around {clock(gank_at)}."
        else:
            action = "Check their start and river wards before trading."
        if start:
            action += f" They start on the {start} side, so the opposite lanes are safest before the first clear ends."
        if style == "early":
            action += " Place defensive vision before 3:00."
        if summary["invade"] >= .3:
            action += " Cover jungle entrances at level one."
    else:
        if first_at:
            action = (f"Our {name} usually reaches a lane around {clock(first_at)}. Plan the first cover or gank "
                      "for the lane that will have priority by then, and ward the opposite river first.")
        else:
            action = "Check wave positions and enemy start before choosing the first cover or gank."
        if first_lane:
            action += f" History favours {first_lane.lower()} for the first visit. Go there if the wave allows."
        if gank_lane:
            action += f" First ganks most often went {gank_lane.lower()}, with a median of {clock(gank_at)}."
    scope = scope_text(label, team, name, games)
    if span := span_text(sources):
        scope += f" · {span}"
    return {"title": title, "action": action, "evidence": evidence, "tone": "enemy" if opposing else "info",
            "scope": scope, "firstLane": first_lane, "wardCall": ward_call, **timings,
            "confidence": confidence(games), "player": player, "level4At": level_four, "start": observed_start,
            "map": {"kind": "jungle", "side": "theirs" if opposing else "ours",
                    "firstLane": gank_lane or first_lane, "start": observed_start}}


def roam_card(pairs, base, team, support, bot, catalog, bot_verdict, *, opposing):
    if opposing:
        rows, label, _ = scoped(pairs, team, lambda row: row["roles"]["Support"] == support,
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
        return {"title": f"{name} can roam", "call": f"{name} can roam: crash the bot wave first, then move {target}", "tone": "gain", "scope": scope, "evidence": evidence, "map": roam_place,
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


def objective_card(pairs, base, team, *, opposing, side=None):
    rows = recent_rows(pairs, team)
    if len(rows) < MIN_GAMES:
        return None
    league = (base.get("objectives") or {})
    on_side = [row for row in team_rows(pairs, team, recent=True) if side and row.get("side") == side][:RECENT]
    evidence, choices = [], []
    for key, label, source in OBJECTIVE_KEYS:
        hits = [objective_value(row, key, source) for row in rows]
        times = [(row["metrics"] if source == "metrics" else row["profile"].get("objectives", {})).get(key + "At")
                 for row in rows]
        known = [hit for hit in hits if hit is not None]
        if len(known) < MIN_GAMES:
            continue
        won = [time for hit, time in zip(hits, times) if hit and time]
        timing = f", median {clock(median(won))}" if won else ""
        line = f"Took the {label} in {sum(known)}/{len(known)} games{timing}"
        baseline = (league.get(side) or {}).get(key) if side else None
        baseline = baseline if baseline is not None else (league.get("any") or {}).get(key, .5)
        side_known = [value for row in on_side if (value := objective_value(row, key, source)) is not None]
        if side and side_known:
            line += (f" · last {len(on_side)} on {side}: {sum(side_known)}/{len(side_known)}"
                     f" (league {percent(baseline)} on {side})")
            sample = side_known
        else:
            sample = known
            baseline = (league.get("any") or {}).get(key, .5)
        # Shrink toward the league rate for this side so a 2/2 record does not outrank a steady 8/12.
        rate = (sum(sample) + SIDE_PRIOR_GAMES * baseline) / (len(sample) + SIDE_PRIOR_GAMES)
        evidence.append(line)
        side_wins = [objective_value(row, key + "At", source) for row in on_side if objective_value(row, key, source)]
        timing_sample = [time for time in side_wins if time is not None] or won
        choices.append((abs(rate - baseline), rate - baseline, label, median(timing_sample) if timing_sample else None,
                        side if side_known else None))
    took = [row["profile"]["objectives"].get("firstTurretLane") for row in rows
            if row["profile"].get("objectives", {}).get("firstTurret")]
    if took:
        lane, hits = Counter(took).most_common(1)[0]
        evidence.append(f"Took the first turret in {len(took)}/{len(rows)} games, most often {lane} ({hits})")
    evidence += objective_timeline_lines(rows, team_rows(pairs, team), base)
    if not evidence:
        return None
    lift, signed_lift, label, at, compared_side = max(choices) if choices else (0, 0, "", None, None)
    who = "Their" if opposing else "Our"
    where = f" on {compared_side}" if compared_side else ""
    against = f"the {compared_side}-side league average" if compared_side else "the league average"
    pit = "dragon" if label == "first dragon" else "top-side"
    if lift >= .15 and signed_lift > 0:
        title = f"{who} edge: {label}{where}"
        timing = (f" It usually falls around {clock(at)}, so have bot and mid priority by {clock(max(0, at - 45))}"
                  if at and pit == "dragon" else
                  f" It usually falls around {clock(at)}, so have top and mid priority by {clock(max(0, at - 45))}"
                  if at else "")
        who_takes = "They take" if opposing else "We take"
        action = f"{who_takes} the {label} more often than {against}.{timing}"
        if timing:
            action += ", or trade across the map." if opposing else "."
    elif lift >= .15:
        title = f"{who} gap: {label}{where}"
        action = (f"They concede the {label} more often than {against}. Contest it with lane priority."
                  if opposing else f"We concede the {label} more often than {against}. Prepare a trade or "
                  "reset earlier for it.")
    else:
        title = f"{who} objective results"
        action = "Track lane push and jungle position before choosing the first objective setup."
    place = {"kind": "objective", "side": "theirs" if opposing else "ours",
             "objective": OBJECTIVE_PITS.get(label), "lane": Counter(took).most_common(1)[0][0] if took else None}
    scope = f"{team} · last {len(rows)} games"
    if span := span_text(rows):
        scope += f" · {span}"
    return {"title": title, "action": action, "evidence": evidence, "scope": scope,
            "tone": "enemy" if opposing else "info", "map": place, "games": len(rows),
            "confidence": confidence(len(rows)), "frequent": lift >= .15 and signed_lift > 0,
            "quiet": lift < .15, "objective": label, "objectiveAt": at}


def patch_major(row):
    major = str(row.get("patch", "")).partition(".")[0]
    return int(major) if major.isdecimal() else None


def grub_counts(rows, season):
    if season is None:
        return []
    return [sum(kind == "grub" and ours for _, kind, ours in objectives["timeline"])
            for row in rows if patch_major(row) == season
            and "timeline" in (objectives := row["profile"].get("objectives", {}))]


def objective_timeline_lines(rows, team_history, base):
    """Dragon control, grubs and plates from the full objective timeline, when the data build provides it."""
    early = base.get("early") or {}
    lines = []
    with_timeline = [row["profile"]["objectives"]["timeline"] for row in rows
                     if "timeline" in row["profile"].get("objectives", {})]
    if len(with_timeline) >= MIN_GAMES:
        drakes = [ours for timeline in with_timeline for at, kind, ours in timeline
                  if kind.startswith("dragon:") and at < 20 * 60]
        if drakes:
            lines.append(f"Dragons before 20:00: {sum(drakes)}/{len(drakes)} ({percent(mean(drakes))})")
    season = early.get("grubSeason")
    grubs = grub_counts(team_history, season)
    if len(grubs) >= MIN_GAMES:
        lines.append(f"Void grubs per game on patch {season}.x: {mean(grubs):.1f} across {len(grubs)} games"
                     f" (league {early['grubs']:.1f})")
    plates = [row["profile"]["objectives"]["plates"] for row in rows if "plates" in row["profile"].get("objectives", {})]
    if len(plates) >= MIN_GAMES:
        taken = {lane: mean(entry["taken"].get(lane, 0) for entry in plates) for lane in LANE_ROLES}
        lost = {lane: mean(entry["lost"].get(lane, 0) for entry in plates) for lane in LANE_ROLES}
        lines.append("Plates by 14:00 · " + " · ".join(
            f"{lane} {taken[lane]:.1f} taken / {lost[lane]:.1f} lost" for lane in LANE_ROLES))
    return lines


LANE_ROLES = ("Top", "Mid", "Bot")


def early_baselines(pairs):
    """League reference values for the early-game timeline, from rows that carry the newer signals."""
    archive = [row for row, _ in pairs]
    rows = [row["profile"] for row in archive]
    season = patch_major(max(archive, key=newest, default={}))
    result = {}
    bloods = [fights["firstBlood"] for profile in rows if (fights := profile.get("fights")) and fights.get("firstBlood")]
    if bloods:
        result["firstBloodEarly"] = sum(blood["at"] < 120 for blood in bloods) / len(bloods)
    if grubs := grub_counts(archive, season):
        result.update(grubSeason=season, grubs=mean(grubs))
    recalls = defaultdict(list)
    for profile in rows:
        for role, at in (profile.get("recalls") or {}).items():
            recalls[role].append(at)
    result["recalls"] = {role: median(values) for role, values in recalls.items()}
    ganks = [jungle["firstGankAt"] for profile in rows if (jungle := profile.get("jungle")) and jungle.get("firstGankAt")]
    if ganks:
        result["firstGankAt"] = median(ganks)
    return result


def early_timeline(pairs, base, team, opponent, ours, theirs, catalog, names, jungles, objectives):
    """Compare first blood, the first clear and gank, first resets and first objectives."""
    early = base.get("early") or {}
    steps = []

    def recent_profiles(name):
        return [row["profile"] for row in recent_rows(pairs, name)]

    mine, theirs_rows = recent_profiles(team), recent_profiles(opponent)

    def blood_text(profiles):
        bloods = [fights["firstBlood"] for profile in profiles if (fights := profile.get("fights")) and fights.get("firstBlood")]
        if len(bloods) < MIN_GAMES:
            return [], None
        early_count = sum(blood["at"] < 120 for blood in bloods)
        won = sum(blood["ours"] for blood in bloods)
        times = [blood["at"] for blood in bloods]
        return times, (f"First blood secured in {won}/{len(bloods)} games, median {clock(median(times))}"
                       f" · {early_count}/{len(bloods)} before 2:00")

    (our_times, our_blood), (their_times, their_blood) = blood_text(mine), blood_text(theirs_rows)
    if times := our_times + their_times:
        steps.append({"at": median(times), "label": "First blood", "ours": our_blood, "theirs": their_blood,
                      "note": (f"League: first blood before 2:00 in {percent(early['firstBloodEarly'])} of games"
                               if early.get("firstBloodEarly") is not None else None)})

    def clear_text(card):
        if not card:
            return None
        parts = []
        if card.get("start"):
            parts.append(f"starts {card['start']} side")
        if card.get("level4At") is not None:
            parts.append(f"level 4 at {clock(card['level4At'])}")
        parts.extend(jungle_timing_lines(card))
        return " · ".join(parts)

    clears = [clear_text(jungles[0]), clear_text(jungles[1])]
    if any(clears):
        first = [at for card in jungles if card for at in (card["firstAt"], card["gankAt"]) if at is not None]
        steps.append({"at": min(first) if first else 200, "label": "First clear and gank",
                      "ours": (f"{named(catalog.name(ours['Jungle']), names[0].get('Jungle'))}: {clears[0]}"
                               if clears[0] else None),
                      "theirs": (f"{named(catalog.name(theirs['Jungle']), names[1].get('Jungle'))}: {clears[1]}"
                                 if clears[1] else None),
                      "note": (f"League median first gank {clock(early['firstGankAt'])}"
                               if early.get("firstGankAt") else None)})

    def reset_text(profiles):
        values = defaultdict(list)
        for profile in profiles:
            for role, at in (profile.get("recalls") or {}).items():
                values[role].append(at)
        parts = [f"{role} {clock(median(values[role]))}" for role in ("Bot", "Jungle") if len(values[role]) >= MIN_GAMES]
        return ", ".join(parts) or None

    resets = [reset_text(mine), reset_text(theirs_rows)]
    if any(resets):
        league = early.get("recalls") or {}
        steps.append({"at": league.get("Bot") or 330, "label": "First reset", "ours": resets[0], "theirs": resets[1],
                      "note": ("League median: " + ", ".join(f"{role} {clock(league[role])}" for role in ("Bot", "Jungle")
                                                            if role in league)) if league else None})

    def first_objective(profiles, card):
        firsts = [timeline[0] for profile in profiles
                  if (timeline := profile.get("objectives", {}).get("timeline"))]
        if len(firsts) >= MIN_GAMES:
            at = median(first[0] for first in firsts)
            return at, f"First objective secured in {sum(first[2] for first in firsts)}/{len(firsts)} games · about {clock(at)}"
        if card and card.get("objectiveAt"):
            at = card["objectiveAt"]
            return at, f"{card['objective']} around {clock(at)}"
        return None, None

    firsts = [first_objective(profiles, card) for profiles, card in zip((mine, theirs_rows), objectives)]
    times = [at for at, _ in firsts if at is not None]
    if times:
        steps.append({"at": min(times), "label": "First objective", "ours": firsts[0][1],
                      "theirs": firsts[1][1], "note": None})
    # Read the strip in game time; the sort is stable, so equal times keep their build order.
    return sorted(steps, key=lambda step: step["at"])


def jungle_allocation(lanes, alone, ours, catalog):
    """Split early jungle time across the map: one lane to play for, one to cover, one to leave alone.

    A jungler cannot path away from every lane, so the three calls always name three different lanes.
    `alone` maps a role to its champion's record of holding without jungle help.
    """
    cards = {card["lane"]: card for card in lanes}

    def value(lane):
        card = cards[lane]
        if card["verdict"] == "unknown":
            return 0.
        if card["source"] == "matchup" and card["games"] >= PLAN_GAMES:
            return card["edge"]
        # Different opponents or a handful of games: a hint that never outweighs a measured lane.
        return max(-.4, min(.4, card["edge"] / 2))

    def losing(lane):
        return cards[lane]["verdict"] == "disadvantage" or cards[lane].get("lean") == "behind"

    order = ("Mid", "Bot", "Top")  # Mid first on ties: it opens both river sides.
    play = max(order, key=value)
    rest = [lane for lane in order if lane != play]
    leave = max(rest, key=lambda lane: value(lane) + (HOLDS_ALONE if alone.get(lane) and not losing(lane) else 0))
    cover = next(lane for lane in rest if lane != leave)
    measured = cards[play]["verdict"] == "advantage" or cards[play].get("lean") == "ahead"
    first = {
        "play": ("Play for" if measured else "Start", "gain", "Give this lane the first gank or cover, then use its push to enter the river."
                 if measured else "No lane has a measured lead, so this is a default, not a read. Start here and "
                 "switch to whichever lane gets the first push."),
        "cover": ("Cover", "risk", "This lane is behind on record. Stay close enough to answer a dive, and don't "
                  "start fights here." if losing(cover) else
                  "Stay close enough to answer a dive on the second and third waves. Don't force plays here."),
        "leave": ("Leave", "info", "Path away early. The laner gives up waves instead of asking for help, and calls "
                  "when the enemy jungler shows."),
    }
    result = []
    for key, lane in (("play", play), ("cover", cover), ("leave", leave)):
        card, (verb, tone, action) = cards[lane], first[key]
        evidence = [alone[lane]] if key == "leave" and alone.get(lane) else list(card["notes"][:2])
        if key == "leave" and losing(lane):
            action = "Both remaining lanes are behind on record, this one by less. " + action
        result.append({"call": key, "lane": lane, "tone": tone, "action": action, "evidence": evidence,
                       "title": f"{verb} {lane.lower()}{' alone' if key == 'leave' else ''}: "
                                f"{catalog.name(ours[lane])}",
                       "scope": f"{card['ours']} vs {card['theirs']} · {card['scope']}",
                       "games": card["games"], "confidence": card.get("confidence"), "measured": measured,
                       "map": {"kind": "lane", "lane": lane, "side": "ours"}})
    return result


def analyze_patterns(archive, our_plan, their_plan, catalog, teams, side=None, alone=None):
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

    allocation = jungle_allocation(lanes, alone or {}, ours, catalog)
    if weak:
        counter.append({"title": f"Potential pressure: {weak['label'].lower()}", "tone": "enemy",
                        "map": {"kind": "lane", "lane": weak["lane"], "side": "theirs"}, **sample(weak),
                        "action": f"If they commit to {weak['lane'].lower()}, check {OBJECTIVE_SIDE[weak['lane']]}. "
                                  "Trade across the map only with nearby priority.",
                        "evidence": weak["notes"][:2], "scope": weak["scope"]})
    names = roster(pairs, team), roster(pairs, opponent)
    our_jungle = jungle_card(pairs, base, team, ours["Jungle"], catalog, opposing=False,
                             player=names[0].get("Jungle"))
    our_roam = their_roam = None
    their_jungle = jungle_card(pairs, base, opponent, theirs["Jungle"], catalog, opposing=True,
                               player=names[1].get("Jungle"))
    if our_jungle:
        if focus and their_jungle and their_jungle["map"]["firstLane"] == focus["lane"]:
            our_jungle["action"] += " Both sides may meet there. Check lane priority before contesting."
        our_jungle["action"] += f" The jungle plan starts {allocation[0]['lane'].lower()}."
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
    their_objectives = objective_card(pairs, base, opponent, opposing=True, side=other_side(side))
    our_objectives = objective_card(pairs, base, team, opposing=False, side=side)
    vision += vision_cards(pairs, base, opponent, opposing=True)
    if their_objectives:
        vision.append(their_objectives)
    vision += vision_cards(pairs, base, team, opposing=False)
    if our_objectives:
        vision.append(our_objectives)
    timeline = early_timeline(pairs, base, team, opponent, ours, theirs, catalog, names,
                              (our_jungle, their_jungle), (our_objectives, their_objectives))
    ahead = max((card for card in known if card["lean"] == "ahead"), key=lambda card: card["edge"], default=None)
    behind = min((card for card in known if card["lean"] == "behind"), key=lambda card: card["edge"], default=None)
    lead = focus or weak or ahead or behind
    headline = (f"Consider playing around {focus['label'].lower()}: {focus['ours']} vs {focus['theirs']}" if focus else
                f"Protect {weak['label'].lower()}: {weak['ours']} vs {weak['theirs']}" if weak else
                f"Lean on {ahead['label'].lower()}: {ahead['ours']} vs {ahead['theirs']} has a slight edge" if ahead else
                f"Watch {behind['label'].lower()}: {behind['ours']} vs {behind['theirs']} is slightly behind"
                if behind else None)
    # Up to four short calls for the coaching room, each from measured GRID evidence (never kit rules).
    # The headline itself is shown above them, with its own sample chip.
    calls = []
    if lead:
        play, cover, leave = (row["lane"].lower() for row in allocation)
        # Without a measured lead the first lane is a default, so the call says so instead of borrowing a sample.
        start = f"play for {play}" if allocation[0]["measured"] else f"start {play} by default"
        calls.append({"text": f"Jungle: {start}, cover {cover}, leave {leave} alone", "kind": "jungle",
                      **(sample(allocation[0]) if allocation[0]["measured"] else {})})
    if their_jungle and their_jungle["wardCall"] and their_jungle["map"]["firstLane"]:
        jungler = named(catalog.name(theirs["Jungle"]), names[1].get("Jungle"))
        if lane := their_jungle["gankLane"]:
            timing = f"Their {jungler} most often ganks {lane.lower()} first around {clock(their_jungle['gankAt'])}."
            # The claim rests on the detected ganks, not on every game with this jungler.
            evidence_games = their_jungle["ganks"]["detected"]
        else:
            lane = their_jungle["firstLane"]
            timing = (f"Their {jungler} usually shows {lane.lower()} first, "
                      f"with a median first lane visit of {clock(their_jungle['firstAt'])}.")
            evidence_games = their_jungle["games"]
        calls.append({"text": f"{timing} {their_jungle['wardCall']}", "kind": "jungler",
                      "games": evidence_games, "confidence": confidence(evidence_games)})
    if their_objectives and their_objectives.get("frequent") and their_objectives.get("objectiveAt"):
        calls.append({"text": f"They take the {their_objectives['objective']} more than most teams on their side, "
                              f"around {clock(their_objectives['objectiveAt'])}: have priority 45 seconds earlier",
                      "kind": "objective",
                      "games": their_objectives["games"], "confidence": their_objectives["confidence"]})
    if their_roam and their_roam.get("heavy"):
        calls.append({"text": f"Their {catalog.name(theirs['Support'])} roams often: keep a ward on the "
                              "bot-side river and push bot when it leaves", "kind": "theirRoam",
                      "games": their_roam["games"], "confidence": their_roam["confidence"]})
    if our_roam:
        calls.append({"text": our_roam.get("call") or our_roam["title"], "kind": "ourRoam", "games": our_roam["games"], "confidence": our_roam["confidence"]})
    return {"lanes": lanes, "plan": plan, "counter": counter, "vision": vision, "headline": headline,
            "headlineSample": sample(lead) if lead else None, "jungle": allocation,
            "calls": calls[:4], "watch": {call["kind"]: call["text"] for call in calls}, "timeline": timeline, "names": {"ours": names[0], "theirs": names[1]}}
