"""Caching and indexing must leave analysis results unchanged."""
from collections import Counter
from functools import lru_cache
from itertools import combinations
from math import log1p
import random
import unittest

from draft_room.analysis.contextual import contextual_scores, open_roles
from draft_room.analysis.game_patterns import (
    Pairs, analyze_patterns, archive_view, newest_first, paired_rows, recent_rows, scoped, team_rows,
)
from draft_room.analysis.responses import Demand
from draft_room.analysis.rotation import PARTNERS
from draft_room.domain.champions import PAIRINGS, ROLES
from draft_room.domain.state import schedule
from tests.test_game_patterns import ENEMY, OURS, game, lanes

CHAMPS = [f"C{i}" for i in range(40)]


class Planner:
    def __init__(self, seed):
        rng = random.Random(seed)
        self.weights = {cid: {role: rng.randint(0, 3) for role in rng.sample(ROLES, 2)} for cid in CHAMPS}

    def roles(self, cid):
        return self.weights[cid]

    def plans(self, lineup):
        plan = {}
        for cid in lineup:
            role = next((r for r in self.weights[cid] if r not in plan.values()), None)
            if role is None:
                return []
            plan[cid] = role
        return [plan]


def reference_scores(data, state, order, planners, pool):
    """The pre-index implementation, kept to check exact equality."""
    config = state["config"]
    names = [config[key].casefold() for key in ("team", "opponent")]
    slot = len(state["actions"])
    sequence = [m["id"] for m in state["actions"]]
    games = data.get("context", ())
    earlier = [Counter(), Counter()]
    for past in state["games"]:
        for m in past["actions"]:
            if m["kind"] == "ban":
                earlier[int(m["side"] != past["side"])][m["id"]] += 1

    @lru_cache(None)
    def evidence(index):
        actor = int(order[index]["side"] != order[0]["side"])
        allies = [i for i in range(index) if order[i]["kind"] == "pick" and order[i]["side"] == order[index]["side"]]
        rivals = [i for i in range(index) if order[i]["kind"] == "pick" and order[i]["side"] != order[index]["side"]]
        return [(ids[index], teams[actor], {ids[i] for i in allies}, {ids[i] for i in rivals},
                 index == slot and slot >= 2 and list(ids[index-2:index]) == sequence[-2:],
                 .5 + .5 * (n + 1) / len(games)) for n, (teams, ids) in enumerate(games)]

    def fit(target, lineup):
        planner = planners[target]
        chances = open_roles(planner, lineup)
        scores = {}
        for cid in pool:
            roles = planner.roles(cid)
            mass = sum(roles.values())
            chance = sum(chances[r] * v for r, v in roles.items()) / mass if mass else 0.
            scores[cid] = .38 * (chance - 1)
        return scores

    def scores(index, side, ours, theirs):
        ban = order[index]["kind"] == "ban"
        target = 1-side if ban else side
        result = fit(target, theirs if ban else ours).copy()
        counts = Counter()
        for cid, team, a, b, pair, weight in evidence(index):
            matches = sum(c in a for c in ours) + sum(c in b for c in theirs)
            counts[cid] += weight * (.12 + matches + 2 * pair + 1.5 * (team == names[side]))
        for cid, n in counts.items():
            if cid in result:
                result[cid] += .21 * log1p(n)
        if ban:
            for cid, n in earlier[side].items():
                if cid in result:
                    result[cid] += .26 * log1p(n)
        return result
    return scores


class ContextualIndexTest(unittest.TestCase):
    def test_indexed_scores_match_the_reference_exactly(self):
        rng = random.Random(11)
        order = schedule("red")
        context = [([rng.choice(["a", "b", "c"]), rng.choice(["a", "b", "c"])], rng.sample(CHAMPS, 20))
                   for _ in range(60)]
        actions = [dict(turn, id=cid) for turn, cid in zip(order, context[-1][1][:9])]
        state = {"config": {"team": "A", "opponent": "B"}, "actions": actions,
                 "games": [{"side": "blue", "actions": [{"kind": "ban", "side": "red", "id": "C3"}]}]}
        planners, pool = (Planner(1), Planner(2)), CHAMPS[:30]
        new = contextual_scores({"context": context}, state, order, planners, pool)
        old = reference_scores({"context": context}, state, order, planners, pool)
        for index in range(len(actions), len(order)):
            for side in (0, 1):
                for _ in range(15):
                    ours, theirs = tuple(rng.sample(CHAMPS, 3)), tuple(rng.sample(CHAMPS, 2))
                    self.assertEqual(new(index, side, ours, theirs), old(index, side, ours, theirs))


class PartnerTest(unittest.TestCase):
    def test_partner_map_matches_pairing_lookups(self):
        champions = sorted({cid for pair in PAIRINGS for cid in pair})
        for cid, ally in combinations(champions, 2):
            self.assertEqual(ally in PARTNERS.get(cid, ()), frozenset((cid, ally)) in PAIRINGS)
            self.assertEqual(cid in PARTNERS.get(ally, ()), frozenset((cid, ally)) in PAIRINGS)


class DemandSideTest(unittest.TestCase):
    def test_base_demand_is_cached_per_side(self):
        data = {"slots": [{} for _ in range(20)], "phases": {"2": {"X": 3}}, "patches": {}, "transitions": {},
                "pools": {"a": [{"X": 10}], "b": [{"Y": 10}]}}
        state = {"config": {"first": "blue", "team": "A", "opponent": "B", "patch": ""}}
        model = Demand(data, state)
        ours, _ = model.scores(6, 0, None)
        theirs, _ = model.scores(6, 1, None)
        self.assertGreater(ours["X"], theirs["X"])
        self.assertIn("Y", theirs)
        self.assertNotIn("Y", ours)
        self.assertEqual(Demand(data, state).scores(6, 1, None)[0], theirs)


class ArchiveViewTest(unittest.TestCase):
    def archive(self):
        rows = []
        for index in range(4):
            rows += game(index, OURS, ENEMY, lanes(top=900, bot=-1200))
        # Same day and game as another team-game: the stable newest-first order must keep pair order.
        rows += game(3, OURS, ENEMY, lanes(), team="Example team", opponent="Third")
        rows += game(7, ("Gwen", "Vi", "Ahri", "Ezreal", "Rakan"), ENEMY, lanes(), team="Other")
        return rows

    def test_views_are_cached_per_archive_and_match_plain_lists(self):
        archive = self.archive()
        view = archive_view(archive)
        self.assertIs(archive_view(archive), view)
        self.assertEqual(list(view["pairs"]), paired_rows(archive))
        self.assertEqual(newest_first(archive), sorted(archive, key=lambda r: (r["day"], r["game"]), reverse=True))
        plain = paired_rows(archive)
        for team in ("Example team", "example TEAM", "Rival team", "", "Nobody"):
            for recent in (False, True):
                self.assertEqual(team_rows(view["pairs"], team, recent=recent), team_rows(plain, team, recent=recent))
            keep = lambda row: row["day"] != "2026-10-12"
            self.assertEqual(recent_rows(view["pairs"], team, keep), recent_rows(plain, team, keep))
            args = (lambda row: row["roles"]["Jungle"] == "Vi", lambda row: row["profile"].get("jungle"))
            self.assertEqual(scoped(view["pairs"], team, *args), scoped(plain, team, *args))
        self.assertIsInstance(view["pairs"], Pairs)

    def test_cached_patterns_repeat_and_rebuild_when_the_archive_grows(self):
        archive = self.archive()
        plans = [{cid: role for role, cid in zip(ROLES, champs)} for champs in (OURS, ENEMY)]
        teams = ("Example team", "Rival team")
        first = analyze_patterns(archive, *plans, Names(), teams)
        self.assertEqual(analyze_patterns(archive, *plans, Names(), teams), first)
        self.assertEqual(analyze_patterns(list(archive), *plans, Names(), teams), first)
        archive += game(9, OURS, ENEMY, lanes(top=-2000, bot=2000))
        self.assertEqual(analyze_patterns(archive, *plans, Names(), teams),
                         analyze_patterns(list(archive), *plans, Names(), teams))
        self.assertNotEqual(analyze_patterns(archive, *plans, Names(), teams), first)


class Names:
    def name(self, cid):
        return cid


if __name__ == "__main__":
    unittest.main()
