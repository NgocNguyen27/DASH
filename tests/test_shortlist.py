import unittest
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from draft_room.analysis.coach import complete_draft, score_options
from draft_room.analysis.responses import ResponseHistory
from draft_room.analysis.shortlist import context_bonus, retrieve
from draft_room.domain.champions import Catalog
from draft_room.domain.state import default_state, schedule, validate
from tests.test_responses import fixture


class ShortlistTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.catalog = Catalog(Path(tmp.name) / "champions.json")

    def test_saved_modes_and_context_default(self):
        fresh = validate({}, self.catalog)["config"]
        self.assertTrue(fresh["contextual"])
        self.assertTrue(fresh["expanded"])
        self.assertTrue(fresh["rerank"])
        self.assertTrue(fresh["phaseWeights"])
        self.assertFalse(fresh["packages"])
        self.assertEqual(fresh["strategyMode"], "")
        self.assertFalse(validate({"config": {"contextual": True}}, self.catalog)["config"]["expanded"])
        for explicit in ({"hybrid": True}, {"rotation": False}, {"contextual": False}):
            self.assertFalse(validate({"config": explicit}, self.catalog)["config"]["contextual"])
        for enabled in (False, True):
            state = default_state()
            state["config"].update(expanded=True, rerank=enabled)
            saved = validate(state, self.catalog)
            self.assertEqual(saved, validate(saved, self.catalog))
            self.assertTrue(saved["config"]["expanded"])
            self.assertEqual(saved["config"]["rerank"], enabled)
        state["config"]["banImpact"] = True
        self.assertFalse(validate(state, self.catalog)["config"]["expanded"])

    def test_retrieval_preserves_eligible_roots_and_deduplicates(self):
        rows = [{"id": i} for i in range(40)]
        roots = retrieve(rows, 12, [2, 5, 22, 22, 98, 18, *range(30, 40)])
        self.assertEqual(roots[:12], rows[:12])
        self.assertEqual([r["id"] for r in roots[12:]], [22, 18, 30, 31, 32, 33, 34, 35])
        self.assertEqual(retrieve(rows, 12, [0, 1, 70]), rows[:12])
        self.assertEqual(retrieve(rows, 12, [90]*20 + [22]), rows[:12])

    def test_bonus_is_bounded_with_no_tail_or_missing_bonus(self):
        self.assertEqual(context_bonus(1), .85)
        self.assertEqual(context_bonus(None), 0)
        self.assertEqual(context_bonus(21), 0)
        self.assertTrue(all(context_bonus(i) > context_bonus(i+1) for i in range(1, 21)))

    def test_cached_projection_filters_each_different_ban(self):
        home = dict(picks=Counter(Vi=8, Gnar=4), bans=Counter(), games=12, ban_games=12)
        enemy = dict(picks=Counter(Ahri=9, Jinx=6), bans=Counter(), games=10, ban_games=10)
        cache = {}
        for cid in ("Vi", "Gnar", "Ahri", "Jinx"):
            state = default_state()
            state["actions"] = [dict(schedule("blue")[0], id=cid)]
            for alternate in (None, 1):
                args = state, self.catalog, home, enemy
                self.assertEqual(complete_draft(*args, alternate_slot=alternate),
                                 complete_draft(*args, alternate_slot=alternate, projection_cache=cache))

    def test_live_uses_projected_prefix_and_excludes_unavailable(self):
        state = default_state()
        config = state["config"]
        config.update(team="A", opponent="B", source="grid", first="blue", side="red",
                      expanded=True, rerank=True, phaseWeights=False, disabled=["Azir"])
        history = ResponseHistory()
        actions = [dict(turn, id=r["id"]) for turn, r in zip(schedule("blue"), self.catalog.rows)]
        for i in range(8):
            history.add(fixture(str(i)), actions)
        sample = dict(picks=Counter({r["id"]: 1 for r in self.catalog.rows}), bans=Counter(),
                      games=40, ban_games=40, side=None)
        args = (state, self.catalog, sample, sample, schedule("blue")[0], None, None, {})
        from draft_room.analysis.shortlist import contextual_roots
        with patch("draft_room.analysis.coach.contextual_roots", wraps=contextual_roots) as roots:
            _, rows, _ = score_options(*args, {"responses": history.snapshot()})
            prefix = roots.call_args.args[2]
            self.assertEqual(len(prefix["actions"]), 1)
            blocked = {"Azir", prefix["actions"][0]["id"]}
            self.assertTrue(rows)
            for row in rows:
                self.assertNotIn(row["id"], blocked)
                if "rotationPoints" in row:
                    self.assertEqual(row["contextPoints"], context_bonus(row["contextRank"]))
            self.assertFalse(state["actions"])
            roots.reset_mock()
            _, fallback, _ = score_options(*args, {})
            roots.assert_not_called()
            self.assertFalse(any("contextRank" in row for row in fallback))
