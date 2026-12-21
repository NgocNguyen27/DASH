import unittest
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from draft_room.analysis.coach import score_options
from draft_room.analysis.phase_weights import adjustment, order_options, AGREEMENT_WEIGHTS, PHASE_WEIGHTS, UNIT
from draft_room.analysis.responses import ResponseHistory
from draft_room.analysis.rotation import rotation_lines
from draft_room.backtests.phase_report import evaluate
from draft_room.domain.champions import Catalog
from draft_room.domain.state import default_state, validate, schedule
from tests.test_responses import fixture


class PickPackages(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.catalog = Catalog(Path(temp.name) / "champions.json")
        self.state = default_state()
        self.state["config"].update(team="A", opponent="B", source="grid", phaseWeights=True, packages=True)
        self.home = dict(games=10, ban_games=10, picks=Counter(Vi=7, Ahri=6, Tristana=3, Lulu=3),
                         bans=Counter(Rumble=5))
        self.enemy = dict(games=10, ban_games=10, picks=Counter(Viego=6, Rell=5, Orianna=5, Ashe=6),
                          bans=Counter(Gnar=5))
        self.ids = "Gnar Ornn Sejuani Rakan Ivern Braum Vi Jinx Rell Lulu Ashe Viego Gwen Aatrox Gragas Poppy Azir Ahri Renekton Jax".split()
        self.order = schedule("blue")
        self.actions = [dict(turn, id=cid) for turn, cid in zip(self.order, self.ids)]
        history = ResponseHistory()
        for n in range(12):
            history.add(fixture(str(n)), self.actions)
        self.model = {**history.snapshot(), "contextual": True}

    def test_modes_preserve_prior_choices(self):
        fresh = validate({}, self.catalog)["config"]
        self.assertTrue(fresh["rerank"])
        for phase in (True, False):
            for package in (True, False):
                self.state["config"].update(phaseWeights=phase, packages=package)
                saved = validate(self.state, self.catalog)
                self.assertEqual(saved["config"]["packages"], package)
                self.assertEqual(saved["config"]["phaseWeights"], phase)
        self.state["config"].update(rerank=False, packages=True, phaseWeights=True)
        config = validate(self.state, self.catalog)["config"]
        self.assertFalse(config["phaseWeights"] or config["packages"])

    def test_legality_both_orders_and_nonadjacent_picks(self):
        for first in ("blue", "red"):
            order = schedule(first)
            for slot, offset in ((6,2), (7,0), (8,2), (9,0), (16,2), (17,0)):
                self.state["actions"] = [dict(t,id=c) for t,c in zip(order,self.ids[:slot])]
                self.state["config"].update(first=first, side=order[slot]["side"], disabled=["Bard"])
                lines = rotation_lines(self.state, self.catalog, self.home, self.enemy, {},
                                       self.ids[slot:slot+4], responses=self.model, packages=True)
                self.assertTrue(any("package" in r for r in lines.values()))
                for cid, line in lines.items():
                    if "package" not in line:
                        continue
                    p = line["package"]
                    path = line.get("packageMoves", line["moves"])
                    self.assertEqual(p["adjacent"], offset == 0)
                    self.assertEqual(p["partner"], path[offset]["id"])
                    self.assertEqual(path[offset]["side"], order[slot]["side"])
                    ids = [cid] + [m["id"] for m in path]
                    self.assertEqual(len(ids), len(set(ids)))
                    self.assertFalse(set(ids).intersection(self.ids[:slot]+["Bard"]))
                    self.assertLessEqual(abs(p["points"]), .32)
                    self.assertEqual(len(self.state["actions"]), slot)

    def test_no_package_on_bans_or_final_pick(self):
        for slot in (0, 12, 19):
            self.state["actions"] = self.actions[:slot]
            self.state["config"]["side"] = self.order[slot]["side"]
            lines = rotation_lines(self.state, self.catalog, self.home, self.enemy, {}, [self.ids[slot]],
                                   responses=self.model, packages=True)
            self.assertFalse(any("package" in r for r in lines.values()))

    def test_live_reconciles_package_and_phase_score(self):
        self.state["actions"] = self.actions[:7]
        self.state["config"]["side"] = "red"
        args = (self.state, self.catalog, self.home, self.enemy, self.order[7], None, None, {},
                {"responses": self.model})
        _, rows, _ = score_options(*args)
        row = next(r for r in rows if r.get("package"))
        self.assertEqual(row["package"]["partner"], row["rotationMoves"][0]["id"])
        self.assertEqual(row["phaseWeights"], PHASE_WEIGHTS[2])
        self.assertEqual(adjustment(.25, .1, -.1, UNIT, .13), .38)

    def test_pair_evaluation_keeps_reverse_order_distinct(self):
        rows = []
        for slot, actual in ((8, "X"), (9, "Y"), (12, "Z")):
            rows.append(({"slot": slot, "game": 1, "actual": actual, "phase": 2}, {},
                         [["Y", 1, 0, 0, 0, 0, "X", "X"]]))
        result = evaluate(rows)
        self.assertEqual(result[0][3]["combined"], {"ordered": 0, "unordered": 1})
        # A strong forecast multiplier can still reorder close options; the live weights are plain.
        self.assertEqual(order_options([["X",1,0,0,0,0,None,None],["Y",.5,.2,0,0,0,None,None]],
                                       AGREEMENT_WEIGHTS[3])[0][0], "Y")
        self.assertEqual(order_options([["X",1,0,0,0,0,None,None],["Y",.5,.2,0,0,0,None,None]],
                                       PHASE_WEIGHTS[3])[0][0], "X")
