"""Historical draft demand. The counters contain only completed, released series."""
from collections import Counter, defaultdict, deque
from math import log1p

from draft_room.domain.state import schedule

RESPONSE_FILE = "grid-responses.json"
VERSION = 1


class ResponseHistory:
    def __init__(self):
        self.drafts = deque(maxlen=160)
        self.context = deque(maxlen=160)
        self.transitions = defaultdict(Counter)
        self.players = defaultdict(lambda: deque(maxlen=45))
        self.lineups = {}
        self.results = defaultdict(lambda: deque(maxlen=45))
        self.games = 0

    def add(self, game, actions):
        for team, lineup in ((game.a, game.lineup_a), (game.b, game.lineup_b)):
            if len(lineup) != 5 or len({pid for pid, _ in lineup}) != 5:
                continue
            self.lineups[team.casefold()] = [pid for pid, _ in lineup]
            for pid, cid in lineup:
                self.players[pid].append(cid)
                outcome = getattr(game, "winner_a", None)
                win = None if outcome is None else int(bool(outcome) == (team == game.a))
                self.results[pid].append((cid, win))
        if not actions:
            return
        ids = [a["id"] for a in actions]
        for slot, cid in enumerate(ids[1:], 1):
            self.transitions[f"{slot}|{ids[slot-1]}"][cid] += 1
        self.drafts.append((game.patch, ids))
        first_a = actions[0]["side"] == getattr(game, "side_a", None)
        teams = (game.a, game.b) if first_a else (game.b, game.a)
        self.context.append(([t.casefold() for t in teams], ids))
        self.games += 1

    def snapshot(self, teams=None):
        slots = [Counter() for _ in schedule("blue")]
        phases = defaultdict(Counter)
        patches = defaultdict(Counter)
        order = schedule("blue")
        for patch, ids in self.drafts:
            for slot, cid in enumerate(ids):
                phase = str(order[slot]["phase"])
                slots[slot][cid] += 1
                phases[phase][cid] += 1
                patches[f"{patch}|{phase}"][cid] += 1
        pools, profiles = {}, {}
        for team in self.lineups if teams is None else teams:
            if team in self.lineups:
                pools[team] = [Counter(self.players[pid]) for pid in self.lineups[team]]
                profiles[team] = [list(self.results[pid]) for pid in self.lineups[team]]
        return {"games": self.games, "profiles": profiles, "context": list(self.context), "slots": slots, "phases": dict(phases), "patches": dict(patches),
                "pools": pools, "transitions": {k: dict(v) for k, v in self.transitions.items()}}


class Demand:
    """Smoothed empirical features, not calibrated probabilities."""
    def __init__(self, data, state):
        self.data = data
        config = state["config"]
        self.order = schedule(config["first"])
        self.pool_side = data.get("poolSide")
        self.patch = (state.get("historicalPatch") or config.get("patch", "")).replace("26.", "16.", 1)
        self.pools = []
        for name in (config["team"], config["opponent"]):
            records = data["pools"].get(name.casefold(), ())
            # Strongest individual familiarity, with shrinkage for short careers.
            rates = {}
            for player in records:
                games = sum(player.values())
                for cid, n in player.items():
                    rates[cid] = max(rates.get(cid, 0.), n / (games + 12))
            self.pools.append(rates)
        self.base = {}
        self.links = {}

    def scores(self, slot, side, previous):
        # Base demand depends on the acting side, so key it by (slot, side).
        if (slot, side) not in self.base:
            turn = self.order[slot]
            phase = str(turn["phase"])
            slot_counts = self.data["slots"][slot]
            phase_counts = self.data["phases"].get(phase, {})
            patch_counts = self.data["patches"].get(f"{self.patch}|{phase}", {})
            target = side if turn["kind"] == "pick" else 1 - side
            # A ban targets the other lineup, but the actor determines whether to use player evidence.
            pool = self.pools[target] if self.pool_side in (None, turn["side"]) else {}
            self.base[slot, side] = {
                cid: .19 * log1p(slot_counts.get(cid, 0)) + .18 * log1p(phase_counts.get(cid, 0))
                + .12 * log1p(patch_counts.get(cid, 0)) + .43 * log1p(14 * pool.get(cid, 0))
                for cid in phase_counts.keys() | pool.keys()
            }
        key = f"{slot}|{previous}"
        if key not in self.links:
            links = self.data["transitions"].get(key, {})
            total = sum(links.values())
            self.links[key] = {cid: .27 * log1p(20 * n / (total + 18)) for cid, n in links.items()}
        return self.base[slot, side], self.links[key]
