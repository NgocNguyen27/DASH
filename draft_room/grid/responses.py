"""Build the database-bound draft response snapshot from ordered GRID drafts."""
import argparse
import json
from pathlib import Path

from draft_room.analysis.match_model import grid_database_signature
from draft_room.analysis.responses import RESPONSE_FILE, VERSION, ResponseHistory
from draft_room.artifacts import save_json
from draft_room.backtests.archive import archive
from draft_room.backtests.recommendations import recorded_board
from draft_room.domain.champions import Catalog
from draft_room.grid.evaluate import game_key, read_results
from draft_room.grid.history import csv_rows
from draft_room.grid.lane_scouting import resolve_rosters
from draft_room.paths import GRID_DB, RUNTIME


def release(history, series, drafts):
    prior = []
    for game in series:
        board = recorded_board(game, drafts.get(game.key), prior)
        history.add(game, board[3] if board else None)
        if board:
            prior.append({"actions": board[3]})
        else:
            prior = None


def load_responses(path, database):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if (data["version"] == VERSION and data["database"] == grid_database_signature(database)
                and data["games"] > 0 and len(data["slots"]) == 20
                and all(isinstance(data[k], dict) for k in ("pools", "phases", "patches", "transitions"))):
            return data
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def roster_labels(root, games, catalog):
    # Iterate in the same order as ResponseHistory so labels align with pool indices.
    keys = {game.key for game in games}
    names = {(game_key(row), row["player_id"]): row["player_name"]
             for row in csv_rows(root / "meta/rosters.csv")
             if row["title"] == "lol" and game_key(row) in keys}
    resolved = resolve_rosters(games, catalog)
    labels = {}
    for game in games:
        for index, (team, lineup) in enumerate(((game.a, game.lineup_a), (game.b, game.lineup_b))):
            if len(lineup) != 5 or len({pid for pid, _ in lineup}) != 5:
                continue
            roles = {pid: role for role, (pid, _) in resolved.get(game.key, ({}, {}))[index].items()}
            labels[team.casefold()] = [
                {"name": names.get((game.key, pid), ""), "role": roles.get(pid), "day": str(game.day)}
                for pid, _ in lineup]
    return labels


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("grid_root", type=Path)
    args = parser.parse_args()
    catalog = Catalog(RUNTIME / "champions.json")
    grouped = read_results(args.grid_root, GRID_DB, catalog)
    drafts = archive(args.grid_root, grouped, catalog)["drafts"]
    history = ResponseHistory()
    groups = sorted(grouped, key=lambda series: max(g.day for g in series))
    for group in groups:
        release(history, group, drafts)
    data = history.snapshot()
    data["rosters"] = roster_labels(args.grid_root, [g for group in groups for g in group], catalog)
    data.update(version=VERSION, database=grid_database_signature(GRID_DB))
    save_json(RUNTIME / RESPONSE_FILE, data)
    print(f"Saved {data['games']} ordered drafts and {len(data['pools'])} team lineups.")


if __name__ == "__main__":
    main()
