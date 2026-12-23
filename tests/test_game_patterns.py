import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from zstandard import ZstdCompressor

from draft_room.analysis.game_patterns import (
    LANE_GROUPS, analyze_patterns, archive_view, jungle_card, lane_stats, objective_card, recency_weighted, roster, scoped, span_text,
)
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
        self.assertEqual([(row["call"], row["lane"]) for row in result["jungle"]],
                         [("play", "Top"), ("cover", "Bot"), ("leave", "Mid")])
        self.assertIn("Keep Lulu with Jinx", titles)
        enemy = next(card for card in result["counter"] if card["title"].startswith("Track their"))
        self.assertEqual(enemy["title"], "Track their Sejuani: early lane presence")
        self.assertEqual(enemy["scope"], "Rival team on Sejuani · 8 games · 2026-10 · 1 patch")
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

    def test_recent_gold_counts_more_and_scopes_prefer_the_past_year(self):
        archive = []
        for index, gold in enumerate((-900, 300, 300, 300)):
            rows = game(index, OURS, ENEMY, lanes(top=gold))
            if index == 0:
                for row in rows:
                    row.update(day="2025-02-01", patch="15.3")
            archive.extend(rows)
        view = archive_view(archive)
        matches = [(row, enemy) for row, enemy in view["pairs"] if row["team"] == "Example team"]
        group = LANE_GROUPS[0]
        stats = lane_stats(matches, group)
        self.assertEqual(stats["gold15"], 0)
        self.assertGreater(recency_weighted(stats, matches, group, view["base"]["newest"])["gold15"], 0)
        self.assertEqual(span_text([row for row, _ in matches]), "2025-02 to 2026-10 · 2 patches")
        values, label, sources = scoped(view["pairs"], "Example team", lambda row: True,
                                        lambda row: row["profile"]["lanes"]["Top"]["gold15"], view["base"]["newest"])
        self.assertEqual((values, label), ([300, 300, 300], "team"))
        self.assertEqual(len(sources), 3)

    def test_objective_lift_uses_side_and_shrinks_small_samples(self):
        archive = []
        for index in range(15):
            team = "Example team" if index < 8 else "Other"
            rows = game(index, OURS, ENEMY, lanes(), team=team, opponent="Rival " + str(index))
            for row, side, took in zip(rows, ("red", "blue"), (index < 8, index >= 8)):
                row["side"] = side
                row["metrics"].update(firstDrake=took, firstDrakeAt=360)
            archive.extend(rows)
        result = analyze_patterns(archive, *self.plans, self.catalog, ("Example team", "Rival team"), side="red")
        objective = next(card for card in result["vision"] if card.get("objective"))
        self.assertEqual(objective["title"], "Our edge: first dragon on red")
        self.assertIn("by 5:15", objective["action"])
        self.assertIn("last 8 on red: 8/8", objective["evidence"][0])
        # Only two red games for this team. Strong all-side results do not overwhelm the side prior.
        diluted = [{**row, "side": "blue"} if row["team"] == "Example team" and row["day"] > "2026-10-11"
                   else dict(row) for row in archive]
        # Supply a neutral league prior independently of this small synthetic archive.
        view = archive_view(diluted)
        base = {**view["base"], "objectives": {"red": {"firstDrake": .5}}}
        card = objective_card(view["pairs"], base, "Example team", opposing=False, side="red")
        self.assertEqual(card["title"], "Our objective results")
        self.assertTrue(card["quiet"])

    def test_grubs_compare_the_newest_patch_season_and_dragon_share_has_no_league_average(self):
        archive = []
        for index in range(6):
            blue, red = game(index, OURS, ENEMY, lanes())
            if index < 3:
                for row in (blue, red):
                    row.update(day=f"2025-03-{index + 1:02}", patch="15.5")
            for row, side, ours in ((blue, "blue", True), (red, "red", False)):
                row["side"] = side
                row["profile"]["objectives"]["timeline"] = (
                    [[360, "dragon:ocean", ours], [1200, "dragon:cloud", not ours]]
                    + [[420, "grub", True]] * (3 if index < 3 else 2 if ours else 1)
                )
            archive.extend((blue, red))
        view = archive_view(archive)
        self.assertEqual(view["base"]["early"]["grubSeason"], 16)
        self.assertEqual(view["base"]["early"]["grubs"], 1.5)
        self.assertNotIn("dragonShare", view["base"]["early"])
        card = objective_card(view["pairs"], view["base"], "Example team", opposing=False, side="blue")
        self.assertIn("Void grubs per game on patch 16.x: 2.0 across 3 games (league 1.5)", card["evidence"])
        self.assertIn("Dragons before 20:00: 6/6 (100%)", card["evidence"])

    def test_early_timeline_and_timed_jungle_card_use_named_players(self):
        archive = []
        for index in range(6):
            both = game(index, OURS, ENEMY, lanes(), their_jungle=jungle("Bot", 150))
            for row, name in zip(both, (" Blaber ", f"Inspired-{index}  ")):
                row["players"] = {"Jungle": {"name": name}}
                row["profile"].update(fights={"firstBlood": {"at": 195, "ours": True, "zone": "Bot"}},
                                      recalls={"Bot": 300, "Jungle": 260})
                row["metrics"].update(firstDrake=True, firstDrakeAt=360)
            archive.extend(both)
        view = archive_view(archive)
        self.assertEqual(roster(view["pairs"], "Rival team"), {"Jungle": "Inspired-5"})
        result = analyze_patterns(archive, *self.plans, self.catalog, ("Example team", "Rival team"))
        enemy = next(card for card in result["counter"] if card["title"].startswith("Track their"))
        self.assertIn("Inspired-5", enemy["title"])
        self.assertIn("by 2:00", enemy["action"])
        # Steps read in game time: the first clear here comes before the 3:15 first blood.
        steps = {step["label"]: step for step in result["timeline"]}
        self.assertEqual([step["label"] for step in result["timeline"]],
                         ["First clear and gank", "First blood", "First reset", "First objective"])
        self.assertEqual([step["at"] for step in result["timeline"]],
                         sorted(step["at"] for step in result["timeline"]))
        self.assertEqual(steps["First blood"]["at"], 195)
        self.assertIn("0/6 before 2:00", steps["First blood"]["ours"])

    def test_observed_gank_timing_drives_ward_call_without_a_lane_prediction(self):
        archive = []
        for index in range(6):
            both = game(index, OURS, ENEMY, lanes(), their_jungle=jungle("Bot", 150))
            both[0]["profile"]["jungle"]["ganks"] = []
            lane = "Bot" if index < 3 else "Mid"
            both[1]["profile"]["jungle"].update(
                ganks=[{"lane": lane, "at": 215, "result": "kill"}], firstGank=lane, firstGankAt=215,
                clear={"level4At": 195, "areaAt315": "Bot", "halfAt315": "bot"})
            archive.extend(both)
        result = analyze_patterns(archive, *self.plans, self.catalog, ("Example team", "Rival team"))
        enemy = next(card for card in result["counter"] if card["title"].startswith("Track their"))
        self.assertIsNone(enemy["gankLane"])
        self.assertIsNone(enemy["map"]["firstLane"])
        self.assertEqual((enemy["firstAt"], enemy["gankAt"]), (150, 215))
        self.assertIn("First gank detected in 6/6 games, median 3:35", enemy["evidence"])
        self.assertIn("river vision on both sides by 2:00", enemy["action"])
        clear = next(step for step in result["timeline"] if step["label"] == "First clear and gank")
        self.assertIn("level 4 at 3:15", clear["theirs"])
        self.assertIn("First lane visit detected in 6/6 games, median 2:30", clear["theirs"])
        self.assertIn("First gank detected in 6/6 games, median 3:35", clear["theirs"])
        self.assertIn("First lane visit detected in 6/6 games, median 4:00", clear["ours"])
        self.assertIn("First gank detected in 0/6 games", clear["ours"])

    def test_visit_forecast_survives_sparse_ganks_and_gank_lane_requires_a_majority(self):
        for detected in range(4):
            with self.subTest(detected=detected):
                archive = []
                for index in range(4):
                    rows = game(index, OURS, ENEMY, lanes(), our_jungle=jungle("Bot", 172))
                    rows[0]["profile"]["jungle"]["ganks"] = (
                        [{"lane": "Top" if index < 2 else "Mid", "at": 520, "result": "none"}]
                        if index < detected else [])
                    archive.extend(rows)
                view = archive_view(archive)
                card = jungle_card(view["pairs"], {"newest": view["base"]["newest"]},
                                   "Example team", "Vi", self.catalog, opposing=False)
                self.assertEqual(card["firstAt"], 172)
                self.assertIn("reaches a lane around 2:52", card["action"])
                if detected < 3:
                    self.assertIsNone(card["gankAt"])
                    self.assertIsNone(card["gankLane"])
                    self.assertEqual(card["firstLane"], "Bot")
                    self.assertIn(f"First gank detected in {detected}/4 games", card["evidence"])
                else:
                    self.assertEqual((card["gankAt"], card["gankLane"]), (520, "Top"))
                    self.assertIsNone(card["firstLane"])
                    self.assertIn("First gank detected in 3/4 games, median 8:40 (Top most often)", card["evidence"])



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
        self.assertFalse(result["objectives"]["grub"])
        self.assertEqual(result["objectives"]["grubAt"], 480)
        self.assertEqual(result["objectives"]["timeline"], [[480, "grub", False]])
