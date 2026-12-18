import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from zstandard import ZstdCompressor

from draft_room.analysis.game_patterns import analyze_patterns
from draft_room.domain.champions import Catalog, ROLES
from draft_room.grid.macro_scouting import profile, read_feed


OURS = ("Ornn", "Vi", "Orianna", "Jinx", "Lulu")
ENEMY = ("Gnar", "Sejuani", "Viktor", "Aphelios", "Thresh")


def lanes(top=0, mid=0, jungle=0, bot=0, **extra):
    return {"Top": {"gold10": top, "gold15": top, **extra.get("Top", {})},
            "Mid": {"gold10": mid, "gold15": mid}, "Jungle": {"gold10": jungle, "gold15": jungle},
            "Bot": {"gold10": bot, "gold15": bot}}


def mirror(lane_map):
    return {role: {key: -value if isinstance(value, (int, float)) and not isinstance(value, bool) else value
                   for key, value in lane.items()} for role, lane in lane_map.items()}


def jungle(first_lane="Mid", first_at=240):
    return {"visits": {"Top": 0, "Mid": 1, "Bot": 0}, "start": "top", "invade": False,
            "firstLane": first_lane, "firstLaneAt": first_at}


def game(index, ours, theirs, lane_map, *, team="Example team", opponent="Rival team", win=True,
         our_jungle=None, their_jungle=None, our_support=None, their_support=None):
    rows = []
    for name, rival, picks, lane_values, won, jg, support in (
        (team, opponent, ours, lane_map, win, our_jungle, our_support),
        (opponent, team, theirs, mirror(lane_map), not win, their_jungle, their_support),
    ):
        details = {"lanes": lane_values, "jungle": jg or jungle(),
                   "support": support or {"roam": .1, "roamMid": .05, "roamTop": .05},
                   "vision": {"score": 80, "enemyScore": 80, "controlWards": 11, "supportWards": 4.5},
                   "objectives": {}}
        rows.append({"game": f"g{index}", "day": f"2026-10-{10 + index:02d}", "patch": "16.19", "win": won,
                     "team": name, "opponent": rival, "picks": picks, "roles": dict(zip(ROLES, picks)),
                     "metrics": {}, "profile": details})
    return rows


class GamePatternTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.catalog = Catalog(self.root / "champions.json")
        self.plans = [{cid: role for role, cid in zip(ROLES, champs)} for champs in (OURS, ENEMY)]

    def test_lane_matchups_set_the_focus_and_scout_the_enemy_jungler(self):
        archive = []
        # Eight direct games: enough for a verdict once small samples are pulled toward the usual lane result.
        for index in range(8):
            archive += game(index, OURS, ENEMY, lanes(top=900, bot=-1200),
                            their_jungle=jungle("Bot", 150),
                            our_support={"roam": .3, "roamMid": .25, "roamTop": .05, "firstRoamAt": 300})
        archive += game(8, ("Gwen", "Vi", "Ahri", "Ezreal", "Rakan"), ("Jax", "Viego", "Azir", "Kaisa", "Nautilus"),
                        lanes(), team="Other", opponent="Another")
        archive += game(9, ("Gwen", "Vi", "Ahri", "Ezreal", "Rakan"), ("Jax", "Viego", "Azir", "Kaisa", "Nautilus"),
                        lanes(), team="Other", opponent="Another")
        result = analyze_patterns(archive, *self.plans, self.catalog, ("Example team", "Rival team"))
        top, mid, bot = result["lanes"]
        self.assertEqual((top["verdict"], top["source"]), ("advantage", "matchup"))
        self.assertIn("same top matchup and junglers", top["scope"])
        self.assertEqual(top["example"]["matchScope"], "same top matchup and junglers")
        self.assertEqual(bot["example"]["matchScope"], "same bot duos")
        self.assertEqual(mid["verdict"], "even")
        self.assertEqual(bot["verdict"], "disadvantage")
        self.assertIn("same bot duos", bot["scope"])
        self.assertTrue(result["headline"].startswith("Consider playing around top lane"))
        titles = [card["title"] for card in result["plan"]]
        self.assertIn("Possible focus: play around top lane", titles)
        self.assertIn("Protect bot duo", titles)
        self.assertIn("Keep Lulu with Jinx", titles)
        enemy = next(card for card in result["counter"] if card["title"].startswith("Track their"))
        self.assertEqual(enemy["title"], "Track their Sejuani: early lane presence")
        self.assertEqual(enemy["scope"], "Rival team on Sejuani · 8 games")
        self.assertTrue(any(line.startswith("First lane visited: Bot in 8/8 games (league ")
                            and line.endswith("median first appearance 2:30") for line in enemy["evidence"]))
        self.assertEqual(enemy["firstLane"], "Bot")
        self.assertTrue(any(card["title"].startswith("Potential pressure: bot") for card in result["counter"]))
        # Lane notes describe whichever teams played these champions, never "we".
        self.assertFalse(any(note.startswith(("We ", "They ")) for lane in result["lanes"] for note in lane["notes"]))
        self.assertEqual(top["confidence"], "moderate")
        calls = [call["text"] for call in result["calls"]]
        self.assertNotIn(result["headline"], calls)
        self.assertEqual(result["headlineSample"]["confidence"], "moderate")
        self.assertTrue(any(call.startswith("Their Sejuani usually shows bot first") for call in calls))

    def test_small_samples_do_not_drive_the_plan(self):
        archive = []
        for index in range(4):
            archive += game(index, OURS, ENEMY, lanes(top=900, bot=-1200))
        result = analyze_patterns(archive, *self.plans, self.catalog, ("Example team", "Rival team"))
        top = result["lanes"][0]
        self.assertEqual((top["verdict"], top["confidence"]), ("even", "weak"))
        self.assertFalse(top["planEligible"])
        self.assertIsNone(result["headline"])
        self.assertTrue(any("Sample-adjusted estimate" in note for note in top["notes"]))

    def test_roam_advice_follows_the_measured_bot_gold(self):
        archive = []
        for index in range(6):
            archive += game(index, OURS, ENEMY, lanes(bot=40), team="T" + str(index), opponent="U" + str(index),
                            our_support={"roam": .35, "roamMid": .3, "roamTop": .05, "firstRoamAt": 300})
        result = analyze_patterns(archive, *self.plans, self.catalog, ("Example team", "Rival team"))
        roam = next(card for card in result["plan"] if "Lulu" in card["title"])
        self.assertEqual(roam["title"], "Lulu can roam")
        archive = []
        # Different enemy bot carries each game: no direct bot matchup, so the measured gold decides.
        for index, carry in enumerate(("Kaisa", "Xayah", "Ezreal", "Varus", "Caitlyn", "Ashe")):
            archive += game(index, OURS, ("Gnar", "Sejuani", "Viktor", carry, "Thresh"), lanes(bot=-900),
                            team="T" + str(index), opponent="U" + str(index),
                            our_support={"roam": .35, "roamMid": .3, "roamTop": .05, "firstRoamAt": 300})
        result = analyze_patterns(archive, *self.plans, self.catalog, ("Example team", "Rival team"))
        roam = next(card for card in result["plan"] if "Lulu" in card["title"])
        self.assertEqual(roam["title"], "Keep Lulu with Jinx")
        self.assertIn("bot fell behind when the support left (−900 gold at 10:00)", roam["action"])

    def test_vision_filler_folds_into_one_quiet_card(self):
        archive = []
        for index in range(6):
            archive += game(index, OURS, ENEMY, lanes())
        result = analyze_patterns(archive, *self.plans, self.catalog, ("Example team", "Rival team"))
        titles = [card["title"] for card in result["vision"]]
        self.assertIn("Their vision: nothing unusual", titles)
        self.assertIn("Our vision: nothing unusual", titles)
        self.assertNotIn("Standard Control Ward usage", titles)
        self.assertTrue(all(card.get("quiet") for card in result["vision"] if "nothing unusual" in card["title"]))

    def test_champion_lane_profiles_fill_in_without_direct_matchups(self):
        archive = []
        for index in range(5):
            archive += game(index, OURS, ("Jax", "Viego", "Azir", "Kaisa", "Nautilus"), lanes(top=800),
                            team="A" + str(index), opponent="B" + str(index))
            archive += game(10 + index, ("Gwen", "Viego", "Azir", "Kaisa", "Nautilus"), ENEMY, lanes(top=800),
                            team="C" + str(index), opponent="D" + str(index))
        result = analyze_patterns(archive, *self.plans, self.catalog, ("Example team", "Rival team"))
        top = result["lanes"][0]
        self.assertEqual((top["source"], top["verdict"]), ("champion", "advantage"))
        self.assertIn("Champion lane profiles", top["scope"])
        self.assertEqual(top["notes"], ["Projected +800 gold at 15:00 from each champion's usual lane result"])


class ProfileScoutingTest(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_reads_jungle_route_support_roam_vision_and_objectives(self):
        lineup = {role: ("b" + role, champ) for role, champ in zip(ROLES, OURS)}
        enemy = {role: ("r" + role, champ) for role, champ in zip(ROLES, ENEMY)}
        players = {pid: side for roles, side in ((lineup, "blue"), (enemy, "red")) for pid, _ in roles.values()}
        still = {"bTop": (1000, 11000), "bMid": (6000, 6000), "bBot": (10000, 1000),
                 "rTop": (1500, 12000), "rJungle": (11000, 7000), "rMid": (8500, 8500),
                 "rBot": (11500, 1200), "rSupport": (11600, 1300)}

        def where(pid, second):
            if pid == "bJungle":
                return (11000, 1500) if 150 <= second < 175 or 500 <= second < 560 else (3800, 7900)
            if pid == "bSupport":
                return (7400, 7400) if 300 <= second < 400 else (10200, 1100)
            return still[pid]

        def snapshot(second, **player_fields):
            team_rows = []
            for roles in (lineup, enemy):
                rows = []
                for pid, _ in roles.values():
                    x, y = where(pid, second)
                    rows.append({"id": pid, "position": {"x": x, "y": y}, **player_fields.get(pid, {})})
                team_rows.append({"players": rows})
            return {"type": "player-used-ability",
                    "seriesState": {"games": [{"id": "g", "clock": {"currentSeconds": second}, "teams": team_rows}]}}

        def event(kind, second, **parts):
            return {"type": kind, "seriesState": {"games": [{"id": "g", "clock": {"currentSeconds": second}}]},
                    **parts}

        events = [{"type": "grid-started-feed"}, event("series-started-game", 0, target={"id": "g"})]
        for second in range(0, 905, 5):
            fields = {}
            if second == 500:
                fields["bJungle"] = {"alive": False}
            elif second == 560:
                fields["bJungle"] = {"alive": True}
            if second == 700:
                fields["bSupport"] = {"inventory": {"items": [{"id": "cw", "name": "Control Ward"},
                                                              {"id": "lens", "name": "Oracle Lens"}]}}
            if second == 890:
                fields = {pid: {"visionScore": 20 if pid.startswith("b") else 15} for pid in players}
            events.append(snapshot(second, **fields))
            if second == 200:
                events.append(event("player-purchased-item", 200, actor={"id": "bSupport"}, target={"id": "cw"}))
            if second == 400:
                events.append(event("player-purchased-item", 400, actor={"id": "bSupport"}, target={"id": "cw"}))
                events.append(event("player-!purchased-item", 401, actor={"id": "bSupport"}, target={"id": "cw"}))
            if second == 480:
                events.append(event("player-completed-slayVoidGrub", 480, actor={"id": "rJungle"},
                                    target={"id": "slayVoidGrub"}))
        events.append(event("series-ended-game", 1500, target={"id": "g"}))
        feed = self.root / "profile.zst"
        feed.write_bytes(ZstdCompressor().compress(
            "\n".join(json.dumps({"events": [row]}) for row in events).encode()))
        record = read_feed(feed, {("1", "g"): (players, {"blue": "bJungle", "red": "rJungle"})})[("1", "g")]
        result = profile(record, "blue", "red", lineup, enemy)
        route = result["jungle"]
        self.assertEqual((route["start"], route["invade"]), ("top", False))
        self.assertEqual((route["firstLane"], route["firstLaneAt"]), ("Bot", 150))
        self.assertEqual(route["visits"]["Bot"], 1)
        roam = result["support"]
        self.assertEqual(roam["firstRoamAt"], 300)
        self.assertAlmostEqual(roam["roam"], 20 / 90, places=3)
        self.assertEqual(roam["roamMid"], roam["roam"])
        self.assertEqual(result["vision"]["score"], 100)
        self.assertEqual(result["vision"]["enemyScore"], 75)
        self.assertEqual(result["vision"]["supportWards"], 1)
        self.assertEqual(result["vision"]["supportTrinket"], "Oracle Lens")
        self.assertEqual(result["objectives"], {"grub": False, "grubAt": 480})
