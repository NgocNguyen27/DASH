"""Historical draft demand. The counters contain only completed, released series."""
from collections import Counter, defaultdict, deque
from math import log1p

from draft_room.domain.state import schedule

RESPONSE_FILE = "grid-responses.json"
VERSION = 2
# Each team's own most recent drafts, per phase. Recent drafts count more: meta and patches move faster
# than a team's whole history.
HABIT_DRAFTS, HABIT_HALF_LIFE = 40, 8


class ResponseHistory:
    def __init__(self):
        self.drafts = deque(maxlen=160)
        self.context = deque(maxlen=160)
        self.transitions = defaultdict(Counter)
        self.players = defaultdict(lambda: deque(maxlen=45))
        self.lineups = {}
        self.results = defaultdict(lambda: deque(maxlen=45))
        self.habits = defaultdict(lambda: deque(maxlen=HABIT_DRAFTS))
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
        # The first-pick team acts on the "blue" turns of this schedule.
        order = schedule("blue")
        for index, team in enumerate(teams):
            self.habits[team.casefold()].append([(order[slot]["phase"], cid) for slot, cid in enumerate(ids)
                                                 if cid and (order[slot]["side"] == "blue") == (index == 0)])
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
        pools, profiles, habits = {}, {}, {}
        for team in set(self.lineups) | set(self.habits) if teams is None else teams:
            if team in self.lineups:
                pools[team] = [Counter(self.players[pid]) for pid in self.lineups[team]]
                profiles[team] = [list(self.results[pid]) for pid in self.lineups[team]]
            if self.habits.get(team):
                habits[team] = habit_counts(self.habits[team])
        return {"games": self.games, "profiles": profiles, "context": list(self.context), "slots": slots, "phases": dict(phases), "patches": dict(patches),
                "pools": pools, "habits": habits, "transitions": {k: dict(v) for k, v in self.transitions.items()}}


def habit_counts(drafts):
    """Recency-weighted picks and bans per phase across a team's recent drafts, newest weighing 1."""
    phases = defaultdict(Counter)
    weight = 0.
    for age, own in enumerate(reversed(drafts)):
        share = .5 ** (age / HABIT_HALF_LIFE)
        weight += share
        for phase, cid in own:
            phases[str(phase)][cid] += share
    return {"drafts": len(drafts), "weight": round(weight, 3),
            "phases": {phase: {cid: round(n, 3) for cid, n in row.items()} for phase, row in phases.items()}}


# A team's own habits add to the league prior, trusted by drafts / (drafts + HABIT_SHRINK). Replacing
# the league counts instead, or trusting older drafts as much as recent ones, predicted teams' own moves
# worse in the chronological replays (draft_room.backtests.team_forecast).
HABIT_SHRINK = 6
HABIT_WEIGHT, HABIT_SCALE = .9, 12


class Demand:
    """Smoothed empirical features, not calibrated probabilities.

    League-wide slot, phase, patch and sequence counts set the prior. The acting team's own recent picks in this
    phase, or for a ban its own bans and the other team's picks, and its players' pools add to it.
    """
    def __init__(self, data, state):
        self.data = data
        config = state["config"]
        self.order = schedule(config["first"])
        self.pool_side = data.get("poolSide")
        # teamFirst=False reproduces the league-only forecast for backtests.
        habits = data.get("habits") if data.get("teamFirst", True) else None
        self.habits = [(habits or {}).get(config[key].casefold()) or {} for key in ("team", "opponent")]
        self.trust = [h.get("drafts", 0) / (h.get("drafts", 0) + HABIT_SHRINK) for h in self.habits]
        # A ban forecast weighs the banning team's own habit and what the other team picks, half each.
        # "own" or "threat" alone keep one side for backtests; "threat" alone hurt the validation wins test.
        self.ban_habit = data.get("banHabit", "both")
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
            habit, trust = self.habits[side], self.trust[side]
            own, weight = habit.get("phases", {}).get(phase, {}), habit.get("weight") or 1
            terms = [(trust, own, weight)] if self.ban_habit in ("own", "both") or turn["kind"] == "pick" else []
            if turn["kind"] == "ban" and self.ban_habit in ("threat", "both"):
                # What the banned-against team picks, across both pick phases.
                rival = self.habits[1 - side]
                picks = Counter()
                for pick_phase in ("2", "4"):
                    picks.update(rival.get("phases", {}).get(pick_phase, {}))
                terms.append((self.trust[1 - side], picks, rival.get("weight") or 1))
            share = 1 / len(terms) if terms else 0
            seen = set().union(*(counts.keys() for _, counts, _ in terms)) if terms else set()
            self.base[slot, side] = {
                cid: .19 * log1p(slot_counts.get(cid, 0)) + .18 * log1p(phase_counts.get(cid, 0))
                + .12 * log1p(patch_counts.get(cid, 0)) + .43 * log1p(14 * pool.get(cid, 0))
                + sum(share * t * HABIT_WEIGHT * log1p(HABIT_SCALE * counts.get(cid, 0) / w) for t, counts, w in terms)
                for cid in phase_counts.keys() | pool.keys() | seen
            }
        key = f"{slot}|{previous}"
        if key not in self.links:
            links = self.data["transitions"].get(key, {})
            total = sum(links.values())
            self.links[key] = {cid: .27 * log1p(20 * n / (total + 18)) for cid, n in links.items()}
        return self.base[slot, side], self.links[key]
