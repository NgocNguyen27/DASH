import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from zstandard import ZstdCompressor

from draft_room.domain.champions import ROLES
from draft_room.grid.macro_scouting import (
    EARLY_CLOCK, LATE_EVENT, VERSION, GameEvents, first_reset, read_feed, record_signals, scan_series,
)


def event(kind, second=None, **parts):
    game = {"id": "g", **parts.pop("game", {})}
    if second is not None:
        game["clock"] = {"type": "gameClock", "currentSeconds": second}
    return {"type": kind, "seriesState": {"games": [game]}, **parts}


def snapshot(x):
    return {"teams": [{"players": [{"id": "p1", "position": {"x": x, "y": 500}, "totalMoneyEarned": 100 + x}]},
                      {"players": [{"id": "p2", "position": {"x": 500, "y": x}}]}]}


class MacroFeedFilterTest(unittest.TestCase):
    def test_early_clock_matches_every_second_up_to_fifteen_minutes(self):
        for value in ("0", "45", "120.5", "855", "899.9", "900", "900.5", "-3"):
            self.assertTrue(EARLY_CLOCK.search(f'{{"currentSeconds":{value}}}'), value)
            self.assertTrue(EARLY_CLOCK.search(f'{{"currentSeconds": {value},"x":1}}'), value)
        for value in ("901", "1000", "1200.5", "9000", "null"):
            self.assertIsNone(EARLY_CLOCK.search(f'{{"currentSeconds":{value}}}'), value)

    def test_late_event_needs_the_event_type(self):
        self.assertTrue(LATE_EVENT.search('{"type":"player-destroyed-tower"}'))
        self.assertTrue(LATE_EVENT.search('{"type": "player-!purchased-item"}'))
        self.assertIsNone(LATE_EVENT.search('{"type":"player-purchased-item"}'))
        self.assertIsNone(LATE_EVENT.search('{"supportedEventTypes":["series-ended-game"]}'))

    def test_late_lines_keep_objectives_and_skip_late_snapshots(self):
        events = [event("grid-started-feed"),
                  event("series-started-game", 0, target={"id": "g"}),
                  event("player-used-ability", 600, game=snapshot(600)),
                  event("player-purchased-item", 880, actor={"id": "p1"}, target={"id": "ward"}, game=snapshot(880)),
                  event("player-purchased-item", 950, actor={"id": "p1"}, target={"id": "boots"}, game=snapshot(950)),
                  event("player-used-ability", 1000, game=snapshot(1000)),
                  event("player-!purchased-item", 905, actor={"id": "p1"}, target={"id": "ward"}),
                  event("player-destroyed-tower", 1100, target={"id": "red-turret-top-1"}),
                  event("player-completed-slayDragon", 1200, actor={"id": "p2"}),
                  event("player-killed-player", actor={"id": "p1"}, target={"id": "p2"}),
                  event("series-ended-game", 1500, target={"id": "g"})]
        with TemporaryDirectory() as temp:
            feed = Path(temp) / "feed.zst"
            feed.write_bytes(ZstdCompressor().compress(
                "\n".join(json.dumps({"events": [row]}, separators=(",", ":")) for row in events).encode()))
            with patch("draft_room.grid.macro_scouting.json.loads", wraps=json.loads) as parse:
                record = read_feed(feed, {("1", "g"): ({"p1": "blue", "p2": "red"}, {})})[("1", "g")]
        # Only the two snapshot lines whose clock is past 15:00 without a late event are skipped.
        self.assertEqual(parse.call_count, len(events) - 2)
        self.assertTrue(record.started)
        self.assertEqual(record.ended, 1500)
        self.assertEqual(record.turret_falls, {"red-turret-top-1": 1100})
        self.assertEqual(record.first_drake, (1200, "red"))
        self.assertTrue(record.missing_kill_position)
        self.assertEqual(record.purchases["p1"], [])
        self.assertEqual(record.tracks["p1"], {120: (600, 500), 176: (880, 500)})
        self.assertEqual(record.gold["p1"], (880, 980))


class MacroSignalsTest(unittest.TestCase):
    def test_first_reset_skips_death_respawn_and_keeps_looking(self):
        record = GameEvents()
        record.tracks["bot"] = {0: (1000, 1000), 19: (12000, 1200), 24: (1000, 1000),
                                25: (1000, 1000), 30: (12000, 1200), 42: (1000, 1000)}
        players = {"bot": "blue", "rival": "red"}
        kill = event("player-killed-player", 100, actor={"id": "rival"}, target={"id": "bot"})
        record_signals(record, kill, kill["type"], {}, 100, players)
        self.assertEqual(first_reset(record, "bot", "blue"), 210)
        del record.tracks["bot"][42]
        self.assertIsNone(first_reset(record, "bot", "blue"))

    def test_scans_team_game_signals(self):
        own = {role: ("b" + role, role) for role in ROLES}
        rival = {role: ("r" + role, role) for role in ROLES}
        match = SimpleNamespace(key="series:1:g", day="2026-05-01", patch="16.9", a="A", b="B",
                                side_a="blue", side_b="red", lineup_a=list(own.values()), lineup_b=list(rival.values()),
                                picks_a=list(ROLES), picks_b=list(ROLES), winner_a=True)

        def fighter(pid):
            return {"id": pid, "state": {"name": pid + " name  ", "game": {"position": {"x": 12000, "y": 1200}}}}

        def fight(at, killer, victim):
            return event("player-killed-player", at, actor=fighter(killer), target=fighter(victim))

        def level(at, count):
            def snapshot(completion_count):
                return {"game": {"objectives": [{"id": "increaseLevel", "completionCount": completion_count}]}}

            return event("player-completed-increaseLevel", at, actor={
                "id": "bJungle", "stateDelta": snapshot(1), "state": snapshot(count)})

        def plate(at, actor, who="player", tier="1"):
            return event(f"{who}-completed-destroyTurretPlateBot{tier}", at, actor={"id": actor},
                         game={"teams": [{"id": "A", "side": "blue"}, {"id": "B", "side": "red"}]})

        events = [event("grid-started-feed"), event("series-started-game", 0, target={"id": "g"}),
                  fight(55, "rBot", "bSupport"), level(105, 1), level(125, 2),
                  fight(155, "bJungle", "rBot"), fight(157, "rBot", "bJungle"),
                  fight(182, "rBot", "bJungle"), level(193, 3), level(275, 4), level(350, 5),
                  event("player-completed-slayDragon", 310, actor=fighter("bJungle")),
                  event("player-completed-slayOceanDrake", 311, actor=fighter("bJungle")),
                  event("player-killed-ATierNPC", 312, actor=fighter("bJungle"), target={"id": "oceanDrake"}),
                  plate(620, "bJungle"), plate(620, "bBot"), plate(620, "A", "team"),
                  plate(622, "B", "team", ""), plate(830, "A", "team", "2"), plate(840, "bJungle"),
                  event("player-completed-slayBaron", 1340, actor=fighter("bJungle")),
                  event("series-ended-game", 1550, target={"id": "g"})]
        for at in range(0, 300, 5):
            blue_jungle = ((12010, 1300) if at in (150, 155, 165, 170, 180, 185, 210, 215, 230, 240)
                           else (3800, 7900))
            blue_bot = (1000, 1000) if at <= 30 or at >= 250 else (12000, 1200)
            state = [{"id": pid, "position": {"x": x, "y": y}} for pid, (x, y) in (
                ("bJungle", blue_jungle), ("bBot", blue_bot), ("rBot", (12100, 1200)))]
            events.append(event("snapshot", at, game={"teams": [{"players": state}]}))
        events.sort(key=lambda row: row.get("seriesState", {}).get("games", [{}])[0].get("clock", {}).get("currentSeconds", -1))
        with TemporaryDirectory() as temp:
            feed = Path(temp) / "feed.zst"
            feed.write_bytes(ZstdCompressor().compress("\n".join(json.dumps({"events": [row]}) for row in events).encode()))
            blue, red = scan_series(feed, [match], {match.key: (own, rival)}, {})
        self.assertEqual(VERSION, 3)
        self.assertEqual(blue["players"]["Jungle"], {"id": "bJungle", "name": "bJungle name"})
        self.assertEqual(blue["players"]["Top"], {"id": "bTop", "name": None})
        result = blue["profile"]
        self.assertEqual(result["fights"]["firstBlood"],
                         {"at": 55, "ours": False, "zone": "Bot", "killer": "Bot", "victim": "Support"})
        self.assertTrue(red["profile"]["fights"]["firstBlood"]["ours"])
        self.assertEqual(len(result["fights"]["early"]), 4)
        self.assertEqual(result["levels"]["Jungle"], {"2": 105, "3": 125, "4": 193, "6": 350})
        self.assertEqual(result["jungle"]["clear"], {"level4At": 193, "areaAt315": "jungle", "halfAt315": "top"})
        self.assertEqual(result["jungle"]["ganks"], [
            {"lane": "Bot", "at": 150, "result": "kill"},
            {"lane": "Bot", "at": 180, "result": "death"},
            {"lane": "Bot", "at": 210, "result": "none"}])
        self.assertEqual((result["jungle"]["firstGank"], result["jungle"]["firstGankAt"]), ("Bot", 150))
        self.assertEqual(result["objectives"]["timeline"], [[310, "dragon:ocean", True], [1340, "baron", True]])
        self.assertEqual(result["objectives"]["plates"],
                         {"taken": {"Top": 0, "Mid": 0, "Bot": 1}, "lost": {"Top": 0, "Mid": 0, "Bot": 1}})
        self.assertEqual(result["recalls"]["Bot"], 250)


if __name__ == "__main__":
    unittest.main()
