"""Build compact macro observations from imported GRID game feeds."""

import argparse
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
import json
from pathlib import Path
import re

import zstandard

from draft_room.analysis.match_model import grid_database_signature
from draft_room.artifacts import save_json
from draft_room.domain.champions import Catalog, ROLES
from draft_room.grid.evaluate import read_results
from draft_room.grid.history import csv_rows, status
from draft_room.grid.lane_scouting import resolve_rosters
from draft_room.paths import GRID_DB, RUNTIME

MACRO_FILE = "grid-macro-scouting.json"
VERSION = 3
EARLY_END = 12 * 60
GOLD_END = 15 * 60
GOLD_START = GOLD_END - 45
TEN = 10 * 60
TEN_START = TEN - 45
TRACK_STEP = 5
PLATE_END = 14 * 60
DRAGON_TYPES = ("infernal", "ocean", "cloud", "mountain", "hextech", "chemtech", "elder")
GAME_BOUNDARIES = {"series-started-game", "game-started-gameClock", "series-ended-game"}
# GRID also emits numbered objectives for inner turrets after 14:00. Only read outer-turret objectives.
PLATE = re.compile(r"(player|team)-completed-destroyTurretPlate(Top|Mid|Bot)(\d?)$")
PLATE_KINDS = {f"{who}-completed-destroyTurretPlate{lane}{tier}" for who in ("player", "team")
               for lane in ("Top", "Mid", "Bot") for tier in ("", "1")}
# Kinds that only matter before 15:00, so late lines are not parsed for them.
EARLY_KINDS = PLATE_KINDS | {"player-completed-increaseLevel"}
OBJECTIVE_KINDS = {f"player-completed-slay{kind.title()}Drake" for kind in DRAGON_TYPES} | {
    "player-completed-slayElderDragon", "player-completed-slayBaron", "player-killed-ATierNPC",
    "player-killed-STierNPC"}
ATAKHAN = r"player-completed-slay\w*Atakhan"
EVENTS = GAME_BOUNDARIES | EARLY_KINDS | OBJECTIVE_KINDS | {
    "grid-started-feed", "player-killed-player", "player-destroyed-tower", "team-destroyed-tower",
    "player-completed-slayDragon", "player-completed-slayVoidGrub", "player-completed-slayRiftHerald",
    "player-killed-BTierNPC", "player-purchased-item", "player-!purchased-item",
}
NEAR_FIFTEEN = re.compile(r'"currentSeconds"\s*:\s*(?:85[5-9]|8[6-9]\d|900)(?=[,.}\s])')
EVENT_LINE = re.compile("|".join([re.escape(json.dumps(kind)) for kind in sorted(EVENTS)] + [f'"{ATAKHAN}"']))
# Lines whose every clock is past GOLD_END are parsed only for events that still count then: purchases, scuttles,
# level-ups, plates and player snapshots stop at GOLD_END. EARLY_CLOCK is a superset (900.5 also matches).
LATE_EVENT = re.compile(r'"type"\s*:\s*"(?:%s)"' % "|".join(
    [re.escape(kind) for kind in sorted(EVENTS - EARLY_KINDS - {"player-purchased-item", "player-killed-BTierNPC"})]
    + [ATAKHAN]))
EARLY_CLOCK = re.compile(r'"currentSeconds"\s*:\s*(?:-|(?:900|[1-8]\d\d|\d\d?)(?!\d))')
OUTER_TURRETS = {f"{side}-turret-{role}-1": side for side in ("blue", "red") for role in ("top", "mid", "bot")}
TURRET_LANES = {"top": "Top", "mid": "Mid", "bot": "Bot"}
TRINKETS = {"Oracle Lens", "Farsight Alteration", "Stealth Ward"}
CONTROL_WARD = "Control Ward"
RIVER = 14800
LANE_ROLES = ("Top", "Mid", "Bot")
GANK_RANGE = 2000
STRICT_GANK_RANGE = 1500
VISIT_GAP = 30


def map_zone(x, y):
    """Classify a Summoner's Rift point as (area, owning side, map half)."""
    half = "top" if y > x else "bot"
    owner = "blue" if x + y < RIVER else "red"
    if (x < 4600 and y < 4600) or (x > 10200 and y > 10200):
        return "base", owner, half
    if (x < 1900 and y >= 4600) or (y > 12900 and x <= 10200) or (x < 3200 and y > 11700):
        return "Top", owner, "top"
    if (y < 1900 and x >= 4600) or (x > 12900 and y <= 10200) or (y < 3200 and x > 11700):
        return "Bot", owner, "bot"
    if abs(x - y) < 1100:
        return "Mid", owner, half
    if abs(x + y - RIVER) < 1500:
        return "river", owner, half
    return "jungle", owner, half


def lane_front(x, y):
    """Return the lane when a point lies in the contested section between the outer turrets."""
    area = map_zone(x, y)[0]
    if (area == "Top" and y > 9000 and x < 5800) or (area == "Bot" and x > 9000 and y < 5800) or (
            area == "Mid" and 11500 < x + y < 18100):
        return area
    return None


@dataclass
class GameEvents:
    started: bool = False
    ended: int = 0
    missing_kill_position: bool = False
    towers: dict = field(default_factory=dict)
    fallen_towers: set = field(default_factory=set)
    kills: dict = field(default_factory=lambda: defaultdict(dict))
    gold: dict = field(default_factory=dict)
    first_drake: tuple | None = None
    tracks: dict = field(default_factory=lambda: defaultdict(dict))
    gold_ten: dict = field(default_factory=dict)
    vision: dict = field(default_factory=dict)
    trinkets: dict = field(default_factory=dict)
    item_names: dict = field(default_factory=dict)
    purchases: dict = field(default_factory=lambda: defaultdict(list))
    kill_log: list = field(default_factory=list)
    dives: list = field(default_factory=list)
    turret_falls: dict = field(default_factory=dict)
    firsts: dict = field(default_factory=dict)
    scuttles: list = field(default_factory=list)
    dead: set = field(default_factory=set)
    deaths: dict = field(default_factory=lambda: defaultdict(set))
    names: dict = field(default_factory=dict)
    fights: list = field(default_factory=list)
    untimed_kill: bool = False
    levels: dict = field(default_factory=lambda: defaultdict(dict))
    level_ups: dict = field(default_factory=lambda: defaultdict(int))
    plates: list = field(default_factory=list)
    objective_log: list = field(default_factory=list)


def position(row):
    point = row.get("position") or {}
    x, y = point.get("x"), point.get("y")
    return (x, y) if isinstance(x, (int, float)) and isinstance(y, (int, float)) else None


def event_position(event, field):
    entity = event.get(field) or {}
    for snapshot in (entity.get("state"), entity.get("stateDelta")):
        if snapshot and (point := position(snapshot.get("game") or {})):
            return point
    return None


def record_kill(record, event, second, player_sides, junglers):
    attacker_id = str((event.get("actor") or {}).get("id"))
    victim_id = str((event.get("target") or {}).get("id"))
    side, defending = player_sides.get(attacker_id), player_sides.get(victim_id)
    attacker_xy, victim_xy = event_position(event, "actor"), event_position(event, "target")
    if not (side and defending and attacker_xy and victim_xy):
        record.missing_kill_position = True
        return
    if side == defending:
        return
    x, y = victim_xy
    record.kill_log.append((second, side, map_zone(x, y)[0]))
    if x >= 9750 and (y <= 2100 or (x >= 12550 and y <= 5500)):
        record.kills[side].setdefault("botKill", second)
        if attacker_id == junglers.get(side):
            record.kills[side].setdefault("botJungleKill", second)
    for turret, (tx, ty) in record.towers.items():
        if turret in record.fallen_towers or OUTER_TURRETS[turret] != defending:
            continue
        ax, ay = attacker_xy
        if (x - tx) ** 2 + (y - ty) ** 2 <= 900 ** 2 and (ax - tx) ** 2 + (ay - ty) ** 2 <= 1200 ** 2:
            record.kills[side].setdefault("towerKill", second)
            record.dives.append((second, side, TURRET_LANES[turret.split("-")[2]]))
            break


def record_players(record, game, second, players):
    """Keep position, gold, vision and trinket snapshots for the early game."""
    if not 0 <= second <= GOLD_END:
        return
    bucket = int(second) // TRACK_STEP
    for team in game.get("teams", ()):
        for player in team.get("players", ()):
            pid = str(player.get("id"))
            if pid not in players:
                continue
            remember_name(record, player.get("name"), pid)
            if player.get("alive") is False:
                if pid not in record.dead and not any(0 <= second - at <= 45 for at in record.deaths.get(pid, ())):
                    record.deaths[pid].add(second)
                record.dead.add(pid)
            elif player.get("alive") is True:
                record.dead.discard(pid)
            if pid not in record.dead and (point := position(player)):
                record.tracks[pid][bucket] = point
            gold = player.get("totalMoneyEarned")
            if TEN_START <= second <= TEN and isinstance(gold, (int, float)):
                record.gold_ten[pid] = second, gold
            vision = player.get("visionScore")
            if isinstance(vision, (int, float)) and second >= record.vision.get(pid, (-1, 0))[0]:
                record.vision[pid] = second, vision
            for item in (player.get("inventory") or {}).get("items", ()):
                if name := item.get("name"):
                    record.item_names[str(item.get("id"))] = name
                    if name in TRINKETS:
                        record.trinkets[pid] = second, name


def remember_name(record, name, pid):
    if isinstance(name, str) and (name := name.strip()):
        record.names.setdefault(pid, name)


def team_side(game, team_id, players):
    """Map a team id to its side through the side field or the sides of its players."""
    for team in game.get("teams", ()):
        if str(team.get("id")) != team_id:
            continue
        if team.get("side") in ("blue", "red"):
            return team["side"]
        for player in team.get("players", ()):
            if side := players.get(str(player.get("id"))):
                return side
    return None


def objective_kind(kind, target):
    """Classify an objective event as (timeline kind, source), or None for anything else."""
    if kind in ("player-killed-ATierNPC", "player-killed-STierNPC"):
        name, source = target, "npc"
    elif kind.startswith("player-completed-slay"):
        name, source = kind[len("player-completed-slay"):], "slay"
    else:
        return None
    name = name.lower()
    if name.endswith(("drake", "dragon")):
        dragon = re.sub(r"(drake|dragon)$", "", name)
        return "dragon:" + (dragon if dragon in DRAGON_TYPES else "unknown"), source
    for prefix, label in (("voidgrub", "grub"), ("riftherald", "herald"), ("baron", "baron")):
        if name.startswith(prefix):
            return label, source
    if name.endswith("atakhan"):
        return "atakhan", source
    return None


def record_signals(record, event, kind, game, second, players):
    """Record names, fights from 0:00, level-ups, plates and the objective log."""
    actor = event.get("actor") or {}
    actor_id = str(actor.get("id"))
    if actor_id in players:
        remember_name(record, (actor.get("state") or {}).get("name"), actor_id)
    if kind == "player-killed-player":
        target = event.get("target") or {}
        victim = str(target.get("id"))
        if victim in players:
            remember_name(record, (target.get("state") or {}).get("name"), victim)
            record.deaths[victim].add(second)
        sides = players.get(actor_id), players.get(victim)
        if all(sides) and sides[0] != sides[1]:
            point = event_position(event, "target")
            record.fights.append((second, actor_id, victim, *sides, map_zone(*point)[0] if point else None))
    elif kind == "player-completed-increaseLevel":
        if actor_id not in players:
            return
        count = next((goal["completionCount"] for snapshot in (actor.get("state"), actor.get("stateDelta"))
                      for goal in ((snapshot or {}).get("game") or {}).get("objectives") or ()
                      if goal.get("id") == "increaseLevel" and isinstance(goal.get("completionCount"), int)),
                     record.level_ups[actor_id] + 1)
        record.level_ups[actor_id] = max(record.level_ups[actor_id], count)
        record.levels[actor_id].setdefault(count + 1, second)
    elif match := PLATE.match(kind):
        who, lane, tier = match.groups()
        if tier not in ("", "1") or second >= PLATE_END:
            return
        side = players.get(actor_id) if who == "player" else team_side(game, actor_id, players)
        if side:
            plate = second, who, actor_id, side, lane
            if plate not in record.plates:
                record.plates.append(plate)
    elif objective := objective_kind(kind, str((event.get("target") or {}).get("id"))):
        side = players.get(actor_id) or (actor.get("state") or {}).get("side")
        if side in ("blue", "red"):
            record.objective_log.append((second, *objective, side))


def read_feed(path, targets):
    """Read deltas and snapshots for the selected (session, game) keys."""
    results = {}
    session = 0
    with zstandard.open(path, "rt", encoding="utf-8") as stream:
        for line in stream:
            if not (EARLY_CLOCK.search(line) and ('"position"' in line or EVENT_LINE.search(line)
                                                  or NEAR_FIFTEEN.search(line)) or LATE_EVENT.search(line)):
                continue
            for event in json.loads(line).get("events", ()):
                kind = event["type"]
                if kind == "grid-started-feed":
                    session += 1
                    continue
                state = event.get("seriesState") or event.get("seriesStateDelta") or {}
                for game in state.get("games", ()):
                    key = str(session or 1), str(game["id"])
                    if key not in targets:
                        continue
                    second = (game.get("clock") or {}).get("currentSeconds")
                    if not isinstance(second, (int, float)):
                        if kind == "player-killed-player":
                            record = results.setdefault(key, GameEvents())
                            record.missing_kill_position = record.untimed_kill = True
                        continue
                    if (record := results.get(key)) is None:
                        record = results[key] = GameEvents()
                    players, junglers = targets[key]
                    target = str((event.get("target") or {}).get("id"))
                    if (kind == "series-started-game" and target == key[1]) or (
                            kind == "game-started-gameClock" and second == 0):
                        record.started = True
                        record.towers.update((tower["id"], point) for tower in game.get("structures", ())
                                             if tower["id"] in OUTER_TURRETS and (point := position(tower)))
                    elif kind == "series-ended-game" and target == key[1]:
                        record.ended = second
                    actor = str((event.get("actor") or {}).get("id"))
                    if kind == "player-completed-slayDragon" and (
                            record.first_drake is None or second < record.first_drake[0]):
                        record.first_drake = second, players.get(actor)
                    elif kind in ("player-destroyed-tower", "team-destroyed-tower") and target in OUTER_TURRETS:
                        record.fallen_towers.add(target)
                        record.turret_falls.setdefault(target, second)
                    elif kind == "player-killed-player" and 120 <= second < EARLY_END:
                        record_kill(record, event, second, players, junglers)
                    elif kind in ("player-completed-slayVoidGrub", "player-completed-slayRiftHerald"):
                        label = "grub" if kind.endswith("VoidGrub") else "herald"
                        if players.get(actor) and label not in record.firsts:
                            record.firsts[label] = second, players[actor]
                    elif kind == "player-killed-BTierNPC" and target.startswith("riftScuttler") and second < 300:
                        if players.get(actor):
                            record.scuttles.append((second, players[actor], target[len("riftScuttler"):].lower()))
                    elif kind == "player-purchased-item" and actor in players and second <= GOLD_END:
                        record.purchases[actor].append((second, target))
                    elif kind == "player-!purchased-item" and record.purchases.get(actor):
                        bought = record.purchases[actor]
                        for index in range(len(bought) - 1, -1, -1):
                            if bought[index][1] == target:
                                del bought[index]
                                break
                    if second >= 0 and (not record.ended or kind == "series-ended-game"):
                        record_signals(record, event, kind, game, second, players)
                    record_players(record, game, second, players)
                    if GOLD_START <= second <= GOLD_END:
                        for team in game.get("teams", ()):
                            for player in team.get("players", ()):
                                pid, gold = str(player["id"]), player.get("totalMoneyEarned")
                                if (pid in players and isinstance(gold, (int, float))
                                        and second >= record.gold.get(pid, (0, 0))[0]):
                                    record.gold[pid] = second, gold
    return results


def observations(record, side, enemy_side, lineup, opponent):
    early_covered = record.started and record.ended >= EARLY_END and not record.missing_kill_position
    tower_covered = early_covered and len(record.towers) == len(OUTER_TURRETS)
    own, rival = record.kills.get(side, {}), record.kills.get(enemy_side, {})
    drake = record.first_drake
    result = {}
    if record.started and drake and drake[1]:
        result["firstDrake"] = drake[1] == side
        result["firstDrakeAt"] = drake[0]
    for key, group, event, covered in (
        ("botKill", own, "botKill", early_covered),
        ("botJungleKill", own, "botJungleKill", early_covered and bool(lineup)),
        ("botDeath", rival, "botKill", early_covered),
        ("towerKill", own, "towerKill", tower_covered),
        ("towerDeath", rival, "towerKill", tower_covered),
    ):
        if event in group or covered:
            result[key] = event in group
            if event in group:
                result[key + "At"] = group[event]
    if lineup and opponent:
        for label, roles in (("topGold", ("Top", "Jungle")), ("botGold", ("Bot", "Support"))):
            players = [side_roles[role][0] for side_roles in (lineup, opponent) for role in roles]
            if all(pid in record.gold for pid in players):
                a, b, c, d = (record.gold[pid][1] for pid in players)
                result[label] = round(a + b - c - d)
    return result


def samples(record, pid, start, end):
    first, last = start // TRACK_STEP, end // TRACK_STEP
    return [(bucket * TRACK_STEP, xy) for bucket, xy in sorted(record.tracks.get(pid, {}).items())
            if first <= bucket < last]


def runs(points, matches, minimum=2):
    """Start times of consecutive matching samples, allowing one missing sample."""
    starts, current, previous, count = [], None, None, 0
    for second, xy in points:
        if matches(xy):
            if current is None or second - previous > 2 * TRACK_STEP:
                if current is not None and count >= minimum:
                    starts.append(current)
                current, count = second, 0
            count += 1
            previous = second
    if current is not None and count >= minimum:
        starts.append(current)
    return starts


def lane_visits(route, laner):
    """Start times of jungler appearances near an enemy laner who is in the contested part of the lane."""
    near = []
    for second, (x, y) in route:
        target = laner.get(second)
        close = (target and lane_front(*target) and map_zone(x, y)[0] in LANE_ROLES + ("river",)
                 and (x - target[0]) ** 2 + (y - target[1]) ** 2 <= GANK_RANGE ** 2)
        near.append((second, (x, y) if close else None))
    starts = runs(near, lambda xy: xy is not None, minimum=1)
    return [second for index, second in enumerate(starts) if not index or second - starts[index - 1] >= VISIT_GAP]


def jungle_ganks(record, route, side, opponent):
    ganks = []
    for lane in LANE_ROLES:
        laner = dict(samples(record, opponent[lane][0], 120, TEN))
        previous, last_gank, counted_run = None, -VISIT_GAP, False
        for second, (x, y) in route:
            target = laner.get(second)
            if (not target or map_zone(x, y)[0] != lane
                    or (x - target[0]) ** 2 + (y - target[1]) ** 2 > STRICT_GANK_RANGE ** 2):
                previous, counted_run = None, False
                continue
            if previous is None or second - previous != TRACK_STEP:
                counted_run = False
            elif not counted_run and previous - last_gank >= VISIT_GAP:
                winners = {killer_side for at, _, _, killer_side, _, zone in record.fights
                           if previous <= at <= previous + 20 and zone == lane}
                result = "kill" if side in winners else "death" if winners else "none"
                ganks.append({"lane": lane, "at": previous, "result": result})
                last_gank, counted_run = previous, True
            elif not counted_run:
                # The run started too close to a prior gank. Don't count a later sample from the same run.
                counted_run = True
            previous = second
    return sorted(ganks, key=lambda gank: gank["at"])


def jungle_profile(record, pid, side, opponent):
    enemy = "red" if side == "blue" else "blue"
    route = samples(record, pid, 0, TEN)
    if len(route) < 40:
        return None
    gank_window = [(second, xy) for second, xy in route if second >= 120]
    visits = {role: lane_visits(gank_window, dict(samples(record, opponent[role][0], 120, TEN)))
              for role in LANE_ROLES}
    result = {"visits": {role: len(starts) for role, starts in visits.items()}}
    start = [map_zone(*xy) for second, xy in route if 95 <= second < 140]
    own = [half for area, owner, half in start if area in ("jungle", "river") and owner == side]
    if own:
        result["start"] = max(("top", "bot"), key=own.count)
    early = [map_zone(*xy) for second, xy in route if 20 <= second < 90]
    if early:
        result["invade"] = any(area == "jungle" and owner == enemy for area, owner, _ in early)
    for role, starts in visits.items():
        if starts and starts[0] < result.get("firstLaneAt", TEN):
            result["firstLane"], result["firstLaneAt"] = role, starts[0]
    if scuttle := next((half for _, team, half in sorted(record.scuttles) if team == side), None):
        result["scuttle"] = scuttle
    point = record.tracks.get(pid, {}).get(195 // TRACK_STEP)
    area, _, half = map_zone(*point) if point else (None, None, None)
    result["clear"] = {"level4At": record.levels.get(pid, {}).get(4), "areaAt315": area, "halfAt315": half}
    ganks = result["ganks"] = jungle_ganks(record, gank_window, side, opponent)
    if ganks:
        result["firstGank"], result["firstGankAt"] = ganks[0]["lane"], ganks[0]["at"]
    return result


def support_profile(record, support, bot):
    away, mid, top, together, points = [], 0, 0, 0, []
    duo = dict(samples(record, bot, 150, TEN))
    for second, (x, y) in samples(record, support, 150, TEN):
        partner = duo.get(second)
        area, _, half = map_zone(x, y)
        if not partner or area == "base" or map_zone(*partner)[0] == "base":
            continue
        roaming = (x - partner[0]) ** 2 + (y - partner[1]) ** 2 > 3000 ** 2 and area != "Bot"
        points.append((second, (x, y) if roaming else None))
        if roaming:
            away.append(second)
            mid += area == "Mid"
            top += area == "Top" or (half == "top" and area in ("river", "jungle"))
        else:
            together += 1
    if len(points) < 30:
        return None
    result = {"roam": round(len(away) / len(points), 3), "roamMid": round(mid / len(points), 3),
              "roamTop": round(top / len(points), 3)}
    if first := runs(points, lambda xy: xy is not None, minimum=3):
        result["firstRoamAt"] = first[0]
    swap = [xy for _, xy in samples(record, bot, 60, 240) if map_zone(*xy)[0] == "Top"]
    result["laneSwap"] = len(swap) >= 4
    return result


def vision_profile(record, lineup):
    team = [pid for pid, _ in lineup.values()]
    support, jungle = lineup["Support"][0], lineup["Jungle"][0]
    result = {}
    if all(record.vision.get(pid, (0,))[0] >= GOLD_END - 120 for pid in team):
        result["score"] = round(sum(record.vision[pid][1] for pid in team), 1)
        result["support"] = round(record.vision[support][1], 1)
    if record.item_names and record.purchases:
        wards = {pid: sum(record.item_names.get(item) == CONTROL_WARD for _, item in record.purchases.get(pid, ()))
                 for pid in team}
        result["controlWards"] = sum(wards.values())
        result["supportWards"] = wards[support]
    for label, pid in (("supportTrinket", support), ("jungleTrinket", jungle)):
        if (seen := record.trinkets.get(pid)) and seen[0] >= TEN:
            result[label] = seen[1]
    return result


def objective_timeline(record, side):
    timeline = []
    latest = {}
    for second, kind, source, team in sorted(record.objective_log):
        family = kind.split(":")[0]
        key = team, family
        prior = latest.get(key)
        if prior:
            index, sources = prior
            at, label, ours = timeline[index]
            # Distinct grubs can die within two seconds. Match aliases only across event sources.
            if second == at or (second - at <= 2 and (family != "grub" or source not in sources)):
                if label == "dragon:unknown":
                    timeline[index] = [at, kind, ours]
                sources.add(source)
                continue
        latest[key] = len(timeline), {source}
        timeline.append([second, kind, team == side])
    return timeline


def plate_counts(record, side):
    counts = {key: dict.fromkeys(LANE_ROLES, 0) for key in ("taken", "lost")}
    # A single plate can credit several nearby players and sometimes also their team.
    for _, team, lane in {(second, team, lane) for second, _, _, team, lane in record.plates}:
        counts["taken" if team == side else "lost"][lane] += 1
    return counts


def first_reset(record, pid, side):
    away = False
    deaths = record.deaths.get(pid, ())
    for second, point in samples(record, pid, 0, GOLD_END + TRACK_STEP):
        area, owner, _ = map_zone(*point)
        if area == "base" and owner == side:
            if away and second >= 90 and not any(0 <= second - death <= 45 for death in deaths):
                return second
            away = False
        else:
            away = True
    return None


def profile(record, side, enemy_side, lineup, opponent):
    """Summarize early team play and the full-game objective timeline."""
    if not (record.started and lineup and opponent):
        return {}
    lanes = {}
    for role in LANE_ROLES + ("Jungle",):
        roles = ("Bot", "Support") if role == "Bot" else (role,)
        lane = {}
        for label, snapshot in (("gold10", record.gold_ten), ("gold15", record.gold)):
            pids = [lineup[r][0] for r in roles], [opponent[r][0] for r in roles]
            if all(pid in snapshot for group in pids for pid in group):
                lane[label] = round(sum(snapshot[pid][1] for pid in pids[0])
                                    - sum(snapshot[pid][1] for pid in pids[1]))
        if role in LANE_ROLES and record.ended >= EARLY_END and not record.missing_kill_position:
            lane["kills"] = sum(team == side and zone == role for _, team, zone in record.kill_log)
            lane["deaths"] = sum(team == enemy_side and zone == role for _, team, zone in record.kill_log)
            lane["dive"] = any(team == side and lane_name == role for _, team, lane_name in record.dives)
            lane["dived"] = any(team == enemy_side and lane_name == role for _, team, lane_name in record.dives)
        if role in LANE_ROLES:
            ours = record.turret_falls.get(f"{enemy_side}-turret-{role.lower()}-1")
            theirs = record.turret_falls.get(f"{side}-turret-{role.lower()}-1")
            if ours or theirs:
                lane["firstTurret"] = bool(ours) and (not theirs or ours < theirs)
        lanes[role] = lane
    roles = {pid: role for roster in (lineup, opponent) for role, (pid, _) in roster.items()}
    ordered = sorted(record.fights, key=lambda fight: fight[0])
    fights = [{"at": at, "ours": killer_side == side, "zone": zone,
               "killer": roles.get(killer), "victim": roles.get(victim)}
              for at, killer, victim, killer_side, _, zone in ordered]
    result = {"lanes": lanes, "fights": {"firstBlood": fights[0] if fights and not record.untimed_kill else None,
                                        "early": [fight for fight in fights if fight["at"] < 360][:5]},
              "levels": {role: {str(level): record.levels[pid][level] for level in (2, 3, 4, 6)
                                if level in record.levels[pid]}
                         for role, (pid, _) in lineup.items() if record.levels.get(pid)},
              "recalls": {role: at for role, (pid, _) in lineup.items()
                          if (at := first_reset(record, pid, side)) is not None}}
    if jungle := jungle_profile(record, lineup["Jungle"][0], side, opponent):
        result["jungle"] = jungle
    if enemy_jungle := jungle_profile(record, opponent["Jungle"][0], enemy_side, lineup):
        for role in LANE_ROLES:
            lanes[role]["enemyVisits"] = enemy_jungle["visits"][role]
            if jungle:
                lanes[role]["visits"] = jungle["visits"][role]
    if support := support_profile(record, lineup["Support"][0], lineup["Bot"][0]):
        result["support"] = support
    if vision := vision_profile(record, lineup):
        enemy_vision = vision_profile(record, opponent)
        if "score" in vision and "score" in enemy_vision:
            vision["enemyScore"] = enemy_vision["score"]
        result["vision"] = vision
    objectives = {}
    objectives["timeline"] = objective_timeline(record, side)
    if record.ended >= PLATE_END or record.plates:
        objectives["plates"] = plate_counts(record, side)
    for label, (second, team) in record.firsts.items():
        objectives[label] = team == side
        objectives[label + "At"] = second
    falls = sorted((second, turret) for turret, second in record.turret_falls.items())
    if falls:
        second, turret = falls[0]
        objectives["firstTurret"] = OUTER_TURRETS[turret] == enemy_side
        objectives["firstTurretLane"] = TURRET_LANES[turret.split("-")[2]]
        objectives["firstTurretAt"] = second
    result["objectives"] = objectives
    return result


def scan_series(path, games, assignments, team_names):
    indexed = {tuple(game.key.split(":", 2)[1:]): game for game in games}
    targets = {}
    for key, game in indexed.items():
        roles_a, roles_b = assignments.get(game.key, ({}, {}))
        players = {pid: side for lineup, side in ((game.lineup_a, game.side_a), (game.lineup_b, game.side_b))
                   for pid, _ in lineup}
        junglers = {side: roles["Jungle"][0] for side, roles in ((game.side_a, roles_a), (game.side_b, roles_b))
                    if roles}
        targets[key] = players, junglers
    feed = read_feed(path, targets)
    rows = []
    for key, game in indexed.items():
        roles_a, roles_b = assignments.get(game.key, ({}, {}))
        record = feed.get(key, GameEvents())
        for team, opponent, side, rival, picks, win, lineup, enemy_lineup in (
            (game.a, game.b, game.side_a, game.side_b, game.picks_a, bool(game.winner_a), roles_a, roles_b),
            (game.b, game.a, game.side_b, game.side_a, game.picks_b, not game.winner_a, roles_b, roles_a),
        ):
            if len(set(picks)) != len(ROLES):
                continue
            rows.append({"game": game.key, "day": game.day, "patch": game.patch, "win": win,
                         "team": team_names.get(team, team), "opponent": team_names.get(opponent, opponent),
                         "side": side, "picks": picks,
                         "roles": {role: lineup[role][1] for role in ROLES} if lineup else {},
                         "players": {role: {"id": pid, "name": record.names.get(pid)}
                                     for role, (pid, _) in lineup.items()},
                         "metrics": observations(record, side, rival, lineup, enemy_lineup),
                         "profile": profile(record, side, rival, lineup, enemy_lineup)})
    return rows


def scan_job(job):
    return scan_series(*job)


def build(root, database, catalog, workers):
    grouped = read_results(root, database, catalog)
    teams = {team.casefold(): team for team in status(database)["teams"]}
    games = [game for series in grouped for game in series if game.side_a and game.side_b]
    assignments = resolve_rosters(games, catalog)
    files = {row["series_id"]: (root / row["file"]).resolve() for row in csv_rows(root / "lol/series.csv")}
    groups = defaultdict(list)
    for game in games:
        groups[game.key.split(":", 1)[0]].append(game)
    jobs = []
    feed_root = (root / "lol").resolve()
    for series, prior in groups.items():
        path = files.get(series)
        if path and path.is_relative_to(feed_root) and path.is_file():
            jobs.append((path, prior, {game.key: assignments[game.key] for game in prior if game.key in assignments},
                         teams))
    print(f"Scanning {len(jobs)} GRID series for early macro observations.", flush=True)
    rows = []
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for index, notes in enumerate(pool.map(scan_job, jobs, chunksize=4), 1):
            rows.extend(notes)
            if index % 100 == 0:
                print(f"Scanned {index}/{len(jobs)} series.", flush=True)
    return {"version": VERSION, "database": grid_database_signature(database), "rows": rows}


def load_macro_scouting(path, database):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if (data["version"] == VERSION and data["database"] == grid_database_signature(database)
                and isinstance(data["rows"], list)):
            return data["rows"]
    except (OSError, KeyError, TypeError, ValueError):
        pass
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("grid_root", type=Path)
    parser.add_argument("--workers", type=int, choices=range(1, 13), default=6)
    args = parser.parse_args()
    data = build(args.grid_root, GRID_DB, Catalog(RUNTIME / "champions.json"), args.workers)
    save_json(RUNTIME / MACRO_FILE, data)
    coverage = sum(bool(row["metrics"]) for row in data["rows"])
    print(f"Saved {len(data['rows'])} team-games, {coverage} with macro telemetry.")


if __name__ == "__main__":
    main()
