import sqlite3
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from draft_room.analysis import prep
from draft_room.analysis.coach import analyze, recommendation_reasons
from draft_room.analysis.coaching import live_plans
from draft_room.analysis.draft_strategy import DraftStrategy, PROTECT_POINTS
from draft_room.analysis.execution import STRENGTH, score_strengths
from draft_room.analysis.game_patterns import jungle_allocation, lean_of
from draft_room.analysis.open_rates import count_open, open_games, series_locks, team_open_rates, threat
from draft_room.analysis.opponent_report import build_report, side_advice
from draft_room.analysis.player_briefs import build_briefs
from draft_room.domain.champions import Catalog, ROLES
from draft_room.domain.state import default_state, next_move, transition, validate
from draft_room.grid.history import SCHEMA
from draft_room.web.server import App, saved_champions
from tests.test_game_patterns import ENEMY, OURS, game, lanes


class PrepCase(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.catalog = Catalog(self.root / "champions.json")


class OpenRateTest(PrepCase):
    def test_banned_taken_and_fearless_locked_champions_are_not_open(self):
        moves = [("fly", "pick", "Karma"), ("c9", "pick", "Azir"), ("c9", "ban", "Lucian"), ("fly", "ban", "Vi")]
        picked, closed = open_games(moves, "fly", {"Rumble"})
        self.assertEqual(picked, {"Karma"})
        self.assertEqual(closed, {"Azir", "Lucian", "Vi", "Rumble"})
        # A champion repeated inside the series proves it had no Fearless locks.
        self.assertNotIn("Rumble", open_games(moves, "fly", {"Rumble", "Azir"})[1])

    def test_counts_use_open_games_and_small_samples_are_pulled_back(self):
        counts = count_open([({"Karma"}, set()), (set(), {"Karma"}), ({"Jayce"}, set())])
        self.assertEqual(counts["Karma"], (1, 2))
        self.assertGreater(threat((8, 10)), threat((2, 2)))
        self.assertEqual(threat(None), 0)

    def test_locks_carry_through_a_series_only_after_fearless_began(self):
        rows = [("a", "s", 1, "2026-01-01", ["Vi"]), ("b", "s", 2, "2026-01-01", ["Jax"]),
                ("c", "old", 1, "2025-01-01", ["Vi"]), ("d", "old", 2, "2025-01-01", ["Jax"])]
        locks = series_locks(rows)
        self.assertEqual((locks["a"], locks["b"], locks["d"]), (set(), {"Vi"}, set()))


class JunglePlanTest(PrepCase):
    def card(self, lane, edge, verdict="even", **extra):
        return {"lane": lane, "edge": edge, "verdict": verdict, "source": "matchup", "games": 12, "notes": ["n"],
                "ours": "A", "theirs": "B", "scope": "s", "lean": None, **extra}

    def allocate(self, cards, alone=()):
        ours = dict(zip(ROLES, OURS))
        rows = jungle_allocation(cards, {lane: "Holds." for lane in alone}, ours, self.catalog)
        return {row["call"]: row["lane"] for row in rows}

    def test_every_plan_names_three_different_lanes(self):
        for alone in ((), ("Top", "Mid", "Bot"), ("Bot",)):
            calls = self.allocate([self.card("Top", .2), self.card("Mid", .1), self.card("Bot", 0)], alone)
            self.assertEqual(set(calls), {"play", "cover", "leave"})
            self.assertEqual(set(calls.values()), {"Top", "Mid", "Bot"})

    def test_plays_for_the_best_lane_and_never_abandons_the_losing_one(self):
        calls = self.allocate([self.card("Top", 1.4, "advantage"), self.card("Mid", 0),
                               self.card("Bot", -1.2, "disadvantage")], ("Bot",))
        self.assertEqual(calls, {"play": "Top", "leave": "Mid", "cover": "Bot"})

    def test_a_handful_of_games_does_not_outrank_a_measured_lane(self):
        calls = self.allocate([self.card("Top", 3, games=2), self.card("Mid", .6), self.card("Bot", 0)])
        self.assertEqual(calls["play"], "Mid")

    def test_lean_needs_gold_and_an_agreeing_ahead_count(self):
        self.assertEqual(lean_of("even", .6, .6), "ahead")
        self.assertEqual(lean_of("even", -.6, .4), "behind")
        self.assertIsNone(lean_of("even", .6, .5))
        self.assertIsNone(lean_of("even", .3, .9))
        self.assertIsNone(lean_of("advantage", 2, .9))


class CoachInputTest(PrepCase):
    def test_config_keeps_valid_prep_and_rejects_the_rest(self):
        state = validate({"config": {"roster": {"team": {"Mid": " Loki "}}, "readiness": {"Mid": {"Azir": "ready"}},
                                     "notes": {"plan": "Test poke", "champions": {"Azir": "Hold ult", "Vi": " "}}}},
                         self.catalog)
        config = state["config"]
        self.assertEqual(config["roster"], {"team": {"Mid": "Loki"}, "opponent": {}})
        self.assertEqual(config["notes"], {"plan": "Test poke", "champions": {"Azir": "Hold ult"}})
        self.assertIn("Azir", saved_champions(state))
        for bad in ({"readiness": {"Mid": {"Azir": "great"}}}, {"readiness": {"Coach": {"Azir": "ready"}}},
                    {"roster": {"team": {"Mid": "x" * 33}}}, {"notes": {"champions": {"Nobody": "x"}}},
                    {"notes": {"plan": "x" * 1201}}, {"roster": []}):
            with self.assertRaises(ValueError):
                validate({"config": bad}, self.catalog)

    def test_up_to_three_protected_picks_keep_their_order(self):
        def planned(config):
            return validate({"config": config}, self.catalog)["config"]["plannedPicks"]

        self.assertEqual(planned({"plannedPicks": ["Vi", "Azir", "Vi"]}), ["Vi", "Azir"])
        self.assertEqual(planned({"plannedPick": "Azir"}), ["Azir"])  # Older saves held one.
        self.assertEqual(planned({"plannedPick": ""}), [])
        self.assertIn("Vi", saved_champions({"config": {"plannedPicks": ["Vi"]}}))
        for bad in ("Azir", ["Nobody"], ["Azir", "Vi", "Jinx", "Ahri"]):
            with self.assertRaises(ValueError):
                planned({"plannedPicks": bad})

    def test_counters_to_the_first_protected_pick_matter_most(self):
        evidence = {"archive": {cid: {"Mid": 40} for cid in ("Azir", "Ahri", "Viktor", "Vex")},
                    # Gold totals over six games, seen from the first name of each pair.
                    "lane": {"Mid|Azir|Vex": (-3000, 6), "Mid|Ahri|Vex": (-3000, 6), "Mid|Vex|Viktor": (3000, 6)}}

        def protect(planned, available=("Azir", "Ahri", "Viktor", "Vex")):
            config = {**default_state()["config"], "plannedPicks": planned}
            strategy = DraftStrategy(self.catalog, evidence, config, [], [], set(available), primary_only=True)
            return next(row for row in strategy.ban("Vex") if row["label"] == "Protect the pick")

        row = protect(["Ahri", "Azir", "Viktor"])
        self.assertTrue(row["protectsPlannedPick"])
        self.assertIn("Protects Ahri", row["detail"])
        self.assertEqual(row["points"], PROTECT_POINTS[0])
        # Only the third pick is countered.
        del evidence["lane"]["Mid|Azir|Vex"], evidence["lane"]["Mid|Ahri|Vex"]
        self.assertEqual(protect(["Ahri", "Azir", "Viktor"])["points"], PROTECT_POINTS[2])
        # It moves up once the picks before it are gone.
        self.assertEqual(protect(["Ahri", "Azir", "Viktor"], ("Viktor", "Vex"))["points"], PROTECT_POINTS[0])

    def picks(self, readiness):
        state = default_state()
        state["config"].update(source="demo", readiness=readiness)
        for cid in ("Lucian", "Karma", "Azir", "Jayce", "Nocturne", "Rumble"):
            transition(state, {"type": "apply", "id": cid}, self.catalog)
        return analyze(state, self.catalog, self.root / "grid.sqlite3")["recommendations"]

    def test_readiness_changes_our_picks(self):
        first = self.picks({})[0]
        self.assertNotIn(first["id"], [row["id"] for row in self.picks({"Mid": {first["id"]: "unpractised"}})])
        situational = next((row for row in self.picks({"Mid": {first["id"]: "situational"}}) if row["id"] == first["id"]), None)
        if situational:
            self.assertLess(situational["rankScore"], first["rankScore"])
        ready = next(row for row in self.picks({"Mid": {first["id"]: "ready"}}) if row["id"] == first["id"])
        self.assertEqual(ready["readinessPoints"], prep.POINTS["ready"])
        self.assertIn("Readiness", [entry["label"] for entry in ready["cardReasons"]])
        # The staff's call stays on the card however much other evidence there is.
        crowded = {**ready, "strategyReasons": [{"label": f"Reason {n}", "summary": f"Evidence {n}.", "points": .5}
                                                for n in range(5)]}
        empty = {"picks": {}, "games": 0}
        labels = [entry["label"] for entry in recommendation_reasons(crowded, None, empty, empty, default_state()["config"])]
        self.assertIn("Readiness", labels)

    def test_a_scrim_role_becomes_playable(self):
        roles = prep.with_practised_roles({"teams": {"us": {"Yasuo": {"Top": 3}}}},
                                          {"team": "Us", "readiness": {"Mid": {"Yasuo": "ready", "Vi": "situational"}}})
        self.assertEqual(roles["teams"]["us"], {"Yasuo": {"Top": 3, "Mid": prep.PRACTICE_GAMES}})

    def test_a_named_substitute_brings_their_own_games(self):
        archive = game(1, OURS, ENEMY, lanes())
        archive[0]["players"] = {"Mid": {"name": "Sub"}}
        responses = {"rosters": {"us": [{"name": "Starter", "role": "Mid", "day": "2026-01-01"}]},
                     "pools": {"us": [{"Azir": 9}]}, "profiles": {"us": [[["Azir", 1]]]}}
        result = prep.with_rosters(responses, {"team": "Us", "opponent": "Them", "roster": {"team": {"Mid": "sub"}}}, archive)
        self.assertEqual(result["pools"]["us"], [{"Orianna": 1}])
        self.assertEqual(responses["pools"]["us"], [{"Azir": 9}])

    def test_each_composition_lists_its_own_strengths(self):
        roles = SimpleNamespace(plans=lambda team: [])
        plans = live_plans(["Jinx", "Lulu"], ["Vi"], roles, roles, self.catalog, (["Ours."], ["Theirs."]))
        self.assertEqual(plans[0]["strengths"], [STRENGTH["protect"], "Ours."])
        self.assertEqual(plans[1], {"locks": 1})

    def test_score_factors_wait_for_the_final_draft(self):
        score = {"projected": False, "drivers": [{"label": "Champion form", "points": 2.0},
                                                 {"label": "Player comfort", "points": -1.0}]}
        ours, theirs = score_strengths(score)
        self.assertIn("Recent results", ours[0])
        self.assertIn("Player records", theirs[0])
        self.assertEqual(score_strengths({**score, "projected": True}), ([], []))
        self.assertEqual(score_strengths(None), ([], []))

    def test_every_player_gets_a_short_brief(self):
        plans = [{cid: role for role, cid in zip(ROLES, champs)} for champs in (OURS, ENEMY)]
        briefs = build_briefs(None, "Protect the carry", *plans, self.catalog)
        self.assertEqual([brief["role"] for brief in briefs], list(ROLES))
        self.assertTrue(all(1 <= len(brief["lines"]) <= 3 for brief in briefs))
        self.assertIn("win condition", briefs[3]["lines"][-1])


class ReportTest(PrepCase):
    def setUp(self):
        super().setUp()
        self.path = self.root / "grid.sqlite3"
        self.archive = []
        db = sqlite3.connect(self.path)
        db.executescript(SCHEMA)
        for index in range(10):
            rows = game(index, OURS, ENEMY, lanes(), win=index % 3 == 0)
            for row, side in zip(rows, ("blue", "red")):
                row.update(side=side, players={role: {"name": f"{row['team'][:5]} {role}"} for role in ROLES})
            self.archive += rows
            db.execute("INSERT INTO games VALUES (?,?,?,?,?,?,?,?,?,1)", (
                f"g{index}", f"s{index}", f"2026-10-{10 + index:02d}", 1, "16.19", "Example team", "blue", "Rival team", "red"))
            for team, picks in (("Example team", OURS), ("Rival team", ENEMY)):
                db.executemany("INSERT INTO moves VALUES (?,?,'pick',?)", [(f"g{index}", team, cid) for cid in picks])
            db.execute("INSERT INTO moves VALUES (?,?,'ban','Lucian')", (f"g{index}", "Rival team"))
        db.commit()
        db.close()
        self.state = default_state()
        self.state["config"].update(team="Example team", opponent="Rival team", format=3)

    def test_report_counts_priorities_players_bans_and_head_to_head(self):
        report = build_report(self.state, self.catalog, self.path, self.archive)
        self.assertEqual(len(report["targets"]), 3)
        self.assertTrue(all((row["picked"], row["open"]) == (10, 10) for row in report["priorities"]))
        self.assertEqual(report["bans"][0], {"id": "Lucian", "count": 10, "games": 10})
        self.assertEqual((report["headToHead"]["wins"], report["headToHead"]["games"]), (4, 10))
        self.assertEqual(report["players"][2]["reliesOn"], "Viktor")
        self.assertIsNone(report["review"])

    def test_player_names_come_from_each_team_latest_first(self):
        ours = [row for row in self.archive if row["team"] == "Example team"]
        max(ours, key=lambda row: row["day"])["players"]["Mid"] = {"name": "New mid"}
        report = build_report(self.state, self.catalog, self.path, self.archive)
        self.assertEqual(report["names"]["team"]["Mid"], ["New mid", "Examp Mid"])
        self.assertEqual(report["names"]["opponent"]["Mid"], ["Rival Mid"])

    def test_open_rates_can_stop_before_a_date(self):
        with sqlite3.connect(self.path) as db:
            rates = team_open_rates(db, "Rival team", self.catalog, before="2026-10-13")
        db.close()
        self.assertEqual(rates["Viktor"], (3, 3))

    def test_missing_opponent_is_explained(self):
        self.state["config"]["opponent"] = "Nobody"
        self.assertFalse(build_report(self.state, self.catalog, self.path, self.archive)["ready"])

    def test_review_reports_locks_and_never_targets_a_locked_champion(self):
        picks = {"blue": iter(OURS), "red": iter(ENEMY)}
        while slot := next_move(self.state):
            transition(self.state, {"type": "apply", "id": next(picks[slot["side"]]) if slot["kind"] == "pick" else None},
                       self.catalog)
        transition(self.state, {"type": "finish", "winner": "them"}, self.catalog)
        report = build_report(self.state, self.catalog, self.path, self.archive)
        self.assertEqual(report["targets"], [])
        self.assertEqual(set(report["review"]["locked"]), {*OURS, *ENEMY})
        self.assertTrue(any("draft lost to" in text for text in report["review"]["changes"]))

    def test_side_advice_uses_both_teams(self):
        ours = {"blue": {"wins": 40, "games": 50}, "red": {"wins": 20, "games": 50}}
        theirs = {"blue": {"wins": 30, "games": 50}, "red": {"wins": 15, "games": 50}}
        self.assertEqual(side_advice(ours, theirs)["side"], "blue")
        empty = {side: {"wins": 0, "games": 0} for side in ("blue", "red")}
        self.assertIsNone(side_advice(empty, empty)["side"])

    def saved(self, app):
        app.library.set_password("coach", "test-password-only")
        return app.library.create("coach", self.state)

    def test_the_app_serves_the_report_for_a_saved_series(self):
        app = App("http://127.0.0.1:1", offline=True, runtime=self.root, grid_path=self.path)
        app.macro_scouting = self.archive
        key = self.saved(app)
        result = app.saved_series("/api/series/report", {"id": key, "revision": 0}, "coach", None)
        self.assertTrue(result["report"]["ready"])


if __name__ == "__main__":
    unittest.main()
