import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from zstandard import ZstdCompressor

from draft_room.grid.macro_scouting import EARLY_CLOCK, LATE_EVENT, read_feed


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


if __name__ == "__main__":
    unittest.main()
