import tempfile
import unittest
from pathlib import Path

from draft_room.analysis.coach import continuation_points
from draft_room.analysis.opinion import build_opinion, judge, lane_matchups, player_fit, reason_points, tools_missing
from draft_room.domain.state import default_state
from draft_room.grid.scouting import ordered_pair
from draft_room.web.library import LibraryError
from draft_room.web.server import App


class FakeCatalog:
    def name(self, cid):
        return cid


class FakeScouting:
    def __init__(self, lane=None, versus=None):
        self.data = {"lane": lane or {}, "versus": versus or {}}


def risk(weight, text="risk"):
    return {"label": "Risk", "text": text, "weight": weight}


class JudgeTests(unittest.TestCase):
    option = {"rankScore": 1.0}

    def test_engine_choice_and_close_options(self):
        self.assertEqual(judge("pick", 1, -.2, self.option, [])["level"], "top")
        self.assertEqual(judge("pick", 3, 1.4, self.option, [])["level"], "good")
        self.assertEqual(judge("pick", 9, .2, self.option, [])["level"], "good")

    def test_rank_and_gap_set_playable_and_weak(self):
        self.assertEqual(judge("ban", 6, 1.6, self.option, [])["level"], "playable")
        self.assertIn("5 options higher", judge("ban", 6, 1.6, self.option, [])["text"])
        self.assertEqual(judge("ban", 15, 2.5, self.option, [])["level"], "weak")

    def test_risks_adjust_the_verdict(self):
        self.assertEqual(judge("pick", 1, 0, self.option, [risk(2)])["level"], "tradeoff")
        self.assertEqual(judge("pick", 15, 2.5, self.option, [risk(2), risk(2)])["level"], "risky")
        # One serious risk is not enough to call a low-rated option risky.
        self.assertEqual(judge("pick", 15, 2.5, self.option, [risk(2), risk(1)])["level"], "weak")
        avoid = judge("pick", 1, 0, self.option, [risk(3, "No open lane.")])
        self.assertEqual((avoid["level"], avoid["text"]), ("avoid", "No open lane."))

    def test_missing_option_has_no_read(self):
        self.assertEqual(judge("pick", None, 0, None, [])["level"], "unknown")


class ContextFlagTests(unittest.TestCase):
    def test_line_counts_only_its_own_part_of_the_multi_turn_adjustment(self):
        row = {"rotationPoints": 1.2, "signalPoints": .2, "package": {"points": .1}, "contextPoints": .5,
               "demandPoints": .4}
        self.assertAlmostEqual(continuation_points(row), 0.0)
        self.assertAlmostEqual(continuation_points({**row, "rotationPoints": 1.5}), .3)
        self.assertEqual(continuation_points({}), 0.0)


class FakePlans:
    def plans(self, picks):
        return [{cid: role for cid, role in zip(picks, ("Top", "Jungle", "Mid", "Bot", "Support"))}]

    def tags(self, picks):
        return {}


class ReadTests(unittest.TestCase):
    """The read must follow the engine: what it scores, in the order it weighs it."""

    def option(self, **extra):
        return {"id": "Ahri", "kind": "pick", "rankScore": 2.0, "draftDelta": 0.0, "finalWeights": {"duo": 1, "fit": 1},
                "shortlistScale": 24, "shortlistReasons": [{"label": "Our pick priority", "points": 12}],
                "duoReasons": [{"label": "Mid–Jungle trade-off", "summary": "Joint results lag.", "points": -.2}],
                "cardReasons": [{"label": "Team familiarity", "text": "Picked often.", "context": False},
                                {"label": "Mid–Jungle trade-off", "text": "Joint results lag.", "context": False},
                                {"label": "Possible line", "text": "Red pick Zed", "context": False}],
                "contextRank": 1, "contextPoints": 1.5, "demandPoints": .4,
                "responseEvidence": {"slotCount": 20, "slotGames": 160}, **extra}

    def read(self, option):
        turn = {"kind": "pick", "side": "blue", "phase": 2}
        settings = {"team": "Cloud9 Kia", "opponent": "FlyQuest"}
        sample = {"games": 0, "picks": {}}
        return build_opinion("Ahri", turn, {"option": option, "rank": 1, "considered": None}, [option], None,
                             [], [], FakePlans(), FakePlans(), None, FakeCatalog(), settings, sample, sample, {})

    def test_points_follow_the_weighted_sources(self):
        points = reason_points(self.option())
        self.assertEqual(points["Joint results lag."], -.2)
        self.assertEqual(points["Team familiarity"], .5)

    def test_champion_reasons_lead_the_forecast_closes_and_costs_are_trade_offs(self):
        read = self.read(self.option())
        labels = [row["label"] for row in read["strengths"]]
        # The forecast adds the most points here, but champion-specific reasons come first.
        self.assertEqual(labels[0], "Team familiarity")
        self.assertEqual(labels[-1], "Draft forecast")
        forecast = read["strengths"][-1]["text"]
        self.assertIn("The most likely pick", forecast)
        self.assertIn("Cloud9 Kia's own drafts", forecast)
        self.assertIn("20/160", forecast)
        self.assertIn("Mid–Jungle trade-off", [row["label"] for row in read["risks"]])
        # The simulated line is shown below the read, never as a reason.
        self.assertNotIn("Possible line", [row["label"] for row in read["strengths"]])

    def win_option(self, points, context):
        win = {"label": "Win rate", "text": "Cloud9 Kia · 12/15 wins (80%) vs. 63% overall.", "context": context}
        option = self.option(scoutingReasons=[{"category": "Champion records", "points": points, "summary": "x"}])
        option["cardReasons"] = [win, *option["cardReasons"]]
        return self.read(option)

    def test_a_scored_win_rate_is_a_reason_or_a_trade_off(self):
        good = self.win_option(.3, context=False)
        self.assertIn("Win rate", [row["label"] for row in good["strengths"]])
        self.assertEqual(good["record"], "")
        poor = self.win_option(-.3, context=False)
        self.assertIn("Win rate", [row["label"] for row in poor["risks"]])
        # Unweighted, it stays a footnote rather than a reason.
        footnote = self.win_option(.3, context=True)
        self.assertNotIn("Win rate", [row["label"] for row in footnote["strengths"] + footnote["risks"]])
        self.assertIn("12/15", footnote["record"])

    def test_a_lane_swap_leads_the_reasons(self):
        dodge = {"label": "Flex away from counter", "points": 0.0,
                 "summary": "Gnar takes Top and Jayce moves Mid, dodging Sion (Jayce -516 gold at 15 in 23 Top games)."}
        read = self.read(self.option(strategyReasons=[dodge]))
        self.assertEqual(read["strengths"][0]["label"], "Lane swap")
        self.assertIn("dodging Sion", read["strengths"][0]["text"])
        self.assertNotIn("Untested swap", [row["label"] for row in read["risks"]])
        untested = self.read(self.option(strategyReasons=[{**dodge, "unplayed": "Cloud9 hasn't played Jayce Mid."}]))
        self.assertIn(("Untested swap", "Cloud9 hasn't played Jayce Mid."),
                      [(row["label"], row["text"]) for row in untested["risks"]])
        # A main card that keeps the champion in its usual lane offers the swap as another plan, not its lead.
        main = self.read(self.option(primaryLane="Mid", strategyReasons=[
            {**dodge, "role": "Top", "unplayed": "Cloud9 hasn't played Jayce Mid."}]))
        self.assertNotIn("Lane swap", [row["label"] for row in main["strengths"]])
        swap = next(row for row in main["strengths"] if row["label"] == "Swap option")
        self.assertEqual(swap["text"], dodge["summary"])
        # The swap's risk is listed, but the verdict is about the usual lane.
        self.assertIn("Untested swap", [row["label"] for row in main["risks"]])
        plain = self.read(self.option(primaryLane="Mid", strategyReasons=[{**dodge, "role": "Top"}]))
        self.assertEqual(main["verdict"], plain["verdict"])
        flex = self.read(self.option(optionalFlex="Play Ahri Bot. Their usual lane is Mid."))
        self.assertEqual(flex["strengths"][0]["label"], "Flex plan")

    def test_weak_forecasts_are_not_reasons(self):
        read = self.read(self.option(contextRank=9, demandPoints=-.3))
        self.assertNotIn("Draft forecast", [row["label"] for row in read["strengths"]])
        self.assertIn("Rare at this slot", [row["label"] for row in read["risks"]])


class FlexPlanTests(unittest.TestCase):
    """A flex may move a locked champion only to dodge a revealed counter."""

    def strategy(self, ours, theirs, lane=None):
        from draft_room.analysis.draft_strategy import DraftStrategy
        from draft_room.domain.champions import Catalog
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        evidence = {"archive": {"Jayce": {"Top": 30, "Mid": 10}, "Gnar": {"Top": 40}, "Sion": {"Top": 40}},
                    "lane": lane or {}}
        config = {**default_state()["config"], "team": "A", "opponent": "B"}
        return DraftStrategy(Catalog(Path(folder.name) / "champions.json"), evidence, config, ours, theirs,
                             {"Gnar"}, primary_only=True)

    def test_no_unexplained_move_of_a_locked_champion(self):
        strategy = self.strategy(["Jayce"], [])
        self.assertIsNone(strategy.flex_plan("Gnar", strategy.pick("Gnar")))

    def test_a_revealed_counter_offers_the_swap(self):
        strategy = self.strategy(["Jayce"], ["Sion"], lane={"Top|" + ordered_pair("Jayce", "Sion"): (-4000, 8)})
        reasons = strategy.pick("Gnar")
        priority, text = strategy.flex_plan("Gnar", reasons)
        self.assertEqual(priority, 2)
        self.assertIn("Gnar takes Top and Jayce moves Mid, dodging Sion", text)


class MatchupTests(unittest.TestCase):
    def test_lane_gold_is_read_from_the_candidate_side(self):
        # Ordered pairs store gold for the alphabetically first champion.
        lane = {"Top|" + ordered_pair("Gnar", "Rumble"): (-9000, 15)}
        rows = lane_matchups("Rumble", "Top", ["Gnar"], {"Gnar": {"role": "Top"}},
                             FakeScouting(lane=lane), FakeCatalog())
        self.assertEqual(rows[0]["laneGold"], {"average": 600, "games": 15})
        self.assertEqual(rows[0]["tone"], "edge")
        rows = lane_matchups("Gnar", "Top", ["Rumble"], {"Rumble": {"role": "Top"}},
                             FakeScouting(lane=lane), FakeCatalog())
        self.assertEqual(rows[0]["tone"], "risk")
        self.assertTrue(rows[0]["direct"])
        self.assertIn("Top lane opponent", rows[0]["text"])

    def test_small_samples_stay_neutral_and_other_lanes_use_game_results(self):
        lane = {"Top|" + ordered_pair("Gnar", "Rumble"): (-3000, 3)}
        versus = {ordered_pair("Gnar", "Vi"): (3, 10)}
        rows = lane_matchups("Gnar", "Top", ["Rumble", "Vi"], {"Rumble": {"role": "Top"}, "Vi": {"role": "Jungle"}},
                             FakeScouting(lane=lane, versus=versus), FakeCatalog())
        self.assertEqual([row["id"] for row in rows], ["Rumble", "Vi"])
        self.assertEqual(rows[0]["tone"], "neutral")
        self.assertIn("small sample", rows[0]["text"])
        self.assertEqual((rows[1]["direct"], rows[1]["tone"]), (False, "risk"))
        self.assertEqual(rows[1]["versus"], {"wins": 3, "games": 10})

    def test_no_scouting_means_no_matchups(self):
        self.assertEqual(lane_matchups("Gnar", "Top", ["Rumble"], {}, None, FakeCatalog()), [])

    def test_player_fit_and_composition_gaps(self):
        pools = [{"name": "Thanatos", "role": "Top", "counts": {"Gnar": 4, "Rumble": 6}, "records": {"Gnar": [3, 4]}}]
        self.assertEqual(player_fit("Gnar", "Top", pools)["record"], [3, 4])
        self.assertEqual(player_fit("Jax", "Top", pools)["games"], 0)
        self.assertIsNone(player_fit("Gnar", "Mid", pools))
        self.assertEqual(tools_missing([], "Ahri"), ["engage", "frontline"])


class OpinionEndpointTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.app = App("http://127.0.0.1:8765", True, root, root / "no-grid.sqlite3")
        self.app.library.set_password("Coach", "practice-password")
        self.owner, _ = self.app.library.authenticate("Coach", "practice-password")
        created = self.app.saved_series("/api/series/create", {"config": default_state()["config"]}, self.owner, "")
        self.key = created["seriesId"]

    def ask(self, champion, revision=0):
        return self.app.saved_series("/api/series/opinion", {"id": self.key, "revision": revision,
                                                             "champion": champion}, self.owner, "")["opinion"]

    def test_reads_our_turn_without_saving_anything(self):
        opinion = self.ask("Ahri")
        self.assertEqual((opinion["id"], opinion["kind"], opinion["side"], opinion["team"]),
                         ("Ahri", "ban", "blue", "Cloud9 Kia"))
        self.assertIn(opinion["verdict"]["level"], {"top", "good", "tradeoff", "playable", "weak", "risky"})
        self.assertTrue(opinion["rank"] and opinion["considered"] >= opinion["rank"])
        self.assertNotIn("Ahri", [row["id"] for row in opinion["alternatives"]])
        self.assertEqual(self.app.library.load(self.owner, self.key)[1], 0)

    def test_engine_choice_matches_the_shortlist(self):
        analysis = self.app.full_state(self.app.library.load(self.owner, self.key)[0])["analysis"]
        best = analysis["recommendations"][0]["id"]
        opinion = self.ask(best)
        self.assertEqual((opinion["rank"], opinion["verdict"]["level"]), (1, "top"))
        self.assertEqual([row["id"] for row in opinion["alternatives"]],
                         [row["id"] for row in analysis["recommendations"][1:4]])

    def test_opponent_turn_is_read_for_the_opponent(self):
        op = {"type": "apply", "id": "Azir", "side": "blue", "kind": "ban"}
        moved = self.app.saved_series("/api/series/action", {"id": self.key, "revision": 0, "operation": op},
                                      self.owner, "")
        opinion = self.ask("Ahri", moved["revision"])
        self.assertEqual((opinion["side"], opinion["team"], opinion["opponent"]), ("red", "FlyQuest", "Cloud9 Kia"))

    def test_recommendations_carry_the_same_read(self):
        state = self.app.library.load(self.owner, self.key)[0]
        analysis = self.app.full_state(state)["analysis"]
        ours = analysis["recommendations"]
        self.assertTrue(ours and all("read" in row for row in ours))
        top = ours[0]["read"]
        self.assertEqual((top["id"], top["rank"], top["verdict"]["level"], top["side"]),
                         (ours[0]["id"], 1, "top", "blue"))
        self.assertNotIn("alternatives", top)
        for row in analysis["opponentRecommendations"]:
            self.assertEqual((row["read"]["side"], row["read"]["team"]), ("red", "FlyQuest"))
        for row in ours:
            if row.get("optionalFlex"):
                self.assertEqual(row["read"]["verdict"]["level"], "flex")

    def test_rejects_stale_revisions_and_unavailable_champions(self):
        with self.assertRaises(LibraryError) as error:
            self.ask("Ahri", 3)
        self.assertEqual(error.exception.status, 409)
        op = {"type": "apply", "id": "Azir", "side": "blue", "kind": "ban"}
        moved = self.app.saved_series("/api/series/action", {"id": self.key, "revision": 0, "operation": op},
                                      self.owner, "")
        with self.assertRaisesRegex(ValueError, "unavailable"):
            self.ask("Azir", moved["revision"])
        with self.assertRaisesRegex(ValueError, "Choose a champion"):
            self.ask("", moved["revision"])
        with self.assertRaisesRegex(ValueError, "Choose a champion"):
            self.ask("NotAChampion", moved["revision"])


if __name__ == "__main__":
    unittest.main()
