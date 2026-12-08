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
VERSION = 1
EARLY_END = 12 * 60
GOLD_END = 15 * 60
GOLD_START = GOLD_END - 45
GAME_BOUNDARIES = {"series-started-game", "game-started-gameClock", "series-ended-game"}
EVENTS = GAME_BOUNDARIES | {
    "grid-started-feed", "player-killed-player", "player-destroyed-tower", "player-completed-slayDragon",
}
NEAR_FIFTEEN = re.compile(r'"currentSeconds"\s*:\s*(?:85[5-9]|8[6-9]\d|900)(?=[,.}\s])')
EVENT_LINE = re.compile("|".join(re.escape(json.dumps(kind)) for kind in sorted(EVENTS)))
OUTER_TURRETS = {f"{side}-turret-{role}-1": side for side in ("blue", "red") for role in ("top", "mid", "bot")}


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
            break


def read_feed(path, targets):
    """Read deltas and snapshots for the selected (session, game) keys."""
    results = {}
    session = 0
    with zstandard.open(path, "rt", encoding="utf-8") as stream:
        for line in stream:
            if not (EVENT_LINE.search(line) or NEAR_FIFTEEN.search(line)):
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
                            results.setdefault(key, GameEvents()).missing_kill_position = True
                        continue
                    record = results.setdefault(key, GameEvents())
                    players, junglers = targets[key]
                    target = str((event.get("target") or {}).get("id"))
                    if (kind == "series-started-game" and target == key[1]) or (
                            kind == "game-started-gameClock" and second == 0):
                        record.started = True
                        record.towers.update((tower["id"], point) for tower in game.get("structures", ())
                                             if tower["id"] in OUTER_TURRETS and (point := position(tower)))
                    elif kind == "series-ended-game" and target == key[1]:
                        record.ended = second
                    elif kind == "player-completed-slayDragon" and (
                            record.first_drake is None or second < record.first_drake[0]):
                        actor = str((event.get("actor") or {}).get("id"))
                        record.first_drake = second, players.get(actor)
                    elif kind == "player-destroyed-tower" and target in OUTER_TURRETS:
                        record.fallen_towers.add(target)
                    elif kind == "player-killed-player" and 120 <= second < EARLY_END:
                        record_kill(record, event, second, players, junglers)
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
                         "picks": picks, "roles": {role: lineup[role][1] for role in ROLES} if lineup else {},
                         "metrics": observations(record, side, rival, lineup, enemy_lineup)})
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
