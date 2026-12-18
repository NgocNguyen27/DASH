import random
import unittest
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from draft_room.analysis.coach import projection_order, ranked
from draft_room.analysis.draft_strategy import RolePlans
from draft_room.domain.champions import ROLES, Catalog


class ProjectionOrderTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.catalog = Catalog(Path(tmp.name) / "champions.json")

    def test_matches_plain_ranked_ordering(self):
        rng = random.Random(7)
        ids = [row["id"] for row in self.catalog.rows]
        for trial in range(60):
            home = dict(picks=Counter({cid: rng.randint(0, 6) for cid in rng.sample(ids, 25)}),
                        bans=Counter(), games=rng.randint(0, 20), ban_games=10)
            enemy = dict(picks=Counter({cid: rng.randint(0, 6) for cid in rng.sample(ids, 25)}),
                         bans=Counter(), games=rng.randint(0, 20), ban_games=10)
            taken = rng.sample(ids, rng.randint(0, 8))
            ours, theirs = taken[:len(taken) // 2], taken[len(taken) // 2:]
            comfort = tuple(rng.sample(ids, 3)) if trial % 2 else ()
            # Include Xayah/Rakan-style pairings and engage denial in the sample.
            if trial % 3 == 0:
                ours, theirs = ["Rakan", *ours], ["Xayah", *theirs]
            choices = [row for row in self.catalog.rows if row["id"] not in taken]
            for kind in ("ban", "pick"):
                expected = [row["id"] for row in ranked(kind, choices, ours, theirs, home, enemy, comfort,
                                                       self.catalog, limit=None)]
                self.assertEqual(projection_order(kind, choices, ours, theirs, home, enemy, comfort, self.catalog),
                                 expected)
                self.assertEqual(projection_order(kind, choices, ours, theirs, home, enemy, comfort, self.catalog,
                                                  limit=2), expected[:2])


class RoleCoverageTests(unittest.TestCase):
    def test_cached_catalog_roles_follow_current_pools(self):
        with TemporaryDirectory() as tmp:
            catalog = Catalog(Path(tmp) / "champions.json")
            catalog.install([{"id": "Yunara", "name": "Yunara", "roles": [], "image": "", "key": ""}], "1.0.0")
            self.assertEqual(catalog.by_id["Yunara"]["roles"], ["Bot"])
            self.assertIn("Sustained damage", catalog.by_id["Yunara"]["composition"])

    def test_unknown_champion_keeps_lineups_feasible(self):
        with TemporaryDirectory() as tmp:
            catalog = Catalog(Path(tmp) / "champions.json")
            catalog.install([*catalog.rows, {"id": "NewChamp", "name": "New Champ", "image": "", "key": ""}], None)
            plans = RolePlans(catalog, {}, "Team", "")
            self.assertEqual(set(plans.roles("NewChamp")), set(ROLES))
            lineup = ("Orianna", "NewChamp")
            self.assertTrue(plans.plans(lineup))
            self.assertEqual(plans.plans(lineup)[0]["Orianna"], "Mid")


if __name__ == "__main__":
    unittest.main()
