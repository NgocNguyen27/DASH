"""Explain plausible lanes, opponent answers, and composition plans."""

from itertools import product
from math import log

from draft_room.analysis.recommend_evidence import reason
from draft_room.domain.champions import ROLES
from draft_room.grid.scouting import ordered_pair

LANES = ("Top", "Mid", "Bot")
POKE = set("Caitlyn Corki Ezreal Jayce Nidalee Varus Velkoz Xerath Ziggs Zoe".split())
DIVE = set("Akali Camille Diana Galio JarvanIV Kaisa Kennen Malphite Nocturne Rakan Rell Vi Wukong Zac".split())
PEEL = set("Alistar Braum Gragas Ivern Janna Karma Kindred Lulu Milio Nami Poppy Renata Shen TahmKench Taric Thresh Zilean".split())
HYPERCARRY = set("Aphelios Jinx Kayle KogMaw Twitch Vayne Yunara Zeri".split())
SIDE_PRESSURE = set("Camille Fiora Gwen Jax Tryndamere Yorick".split())
WAVE_CLEAR = set("Anivia Azir Hwei Orianna Sivir Taliyah Viktor Xerath Ziggs".split())


def lane_order(role):
    # Sets of strings iterate in a per-process order; keep lanes in a stable order.
    return ROLES.index(role) if role in ROLES else len(ROLES), role


class RolePlans:
    def __init__(self, catalog, data, team, patch, *, team_lanes=True):
        self.catalog = catalog
        self.archive = data.get("archive", {})
        self.team = data.get("teams", {}).get(team.casefold(), {})
        self.patch = data.get("patches", {}).get(patch.replace("26.", "16.", 1), {})
        # With team_lanes, a champion the team plays often keeps only the lanes the team has used (or a
        # common pro lane). Without it, every lane pros play counts, for ideas such as lane swaps.
        self.team_lanes = team_lanes
        self.weights = {}
        self.cache = {}

    def roles(self, cid):
        if cid in self.weights:
            return self.weights[cid]
        archive = self.archive.get(cid, {})
        team = self.team.get(cid, {})
        patch = self.patch.get(cid, {})
        total = sum(archive.values())
        if total >= 4:
            primary = max(archive, key=archive.get)
            eligible = {role for role, n in archive.items() if n >= 2 and n / total >= .02}
            if self.team_lanes and sum(team.values()) >= 5:
                eligible = {role for role in eligible if team.get(role) or archive[role] / total >= .08}
            eligible.update(role for role, n in team.items() if n >= 2 or (n and archive.get(role, 0) >= 2))
            eligible.add(primary)
            weights = {role: (archive.get(role, 0) / total
                              + 1.5 * team.get(role, 0) / (sum(team.values()) + 4)
                              + patch.get(role, 0) / (sum(patch.values()) + 8)) for role in sorted(eligible, key=lane_order)}
        else:
            fallback = self.catalog.by_id.get(cid, {}).get("roles", ())
            weights = {role: .5 + archive.get(role, 0) + team.get(role, 0)
                       for role in sorted(set(fallback) | archive.keys(), key=lane_order)}
            if not weights:
                # A champion with no known lane (e.g. a new release) must not make
                # every lineup containing it infeasible: let it fill any lane, weakly.
                weights = dict.fromkeys(ROLES, .1)
        self.weights[cid] = weights
        return weights

    def primary(self, cid):
        weights = self.roles(cid)
        return max((role for role in ROLES if role in weights), key=weights.get, default=None)

    def plans(self, picks):
        picks = tuple(picks)
        if picks not in self.cache:
            options = [self.roles(cid) for cid in picks]
            plans = [(sum(log(options[i][role]) for i, role in enumerate(roles)), roles)
                     for roles in product(*options) if len(set(roles)) == len(roles)]
            self.cache[picks] = [dict(zip(picks, roles)) for _, roles in sorted(plans, reverse=True)]
        return self.cache[picks]

    def tags(self, picks):
        plans = self.plans(picks)
        result = {}
        for cid in picks:
            if not plans:
                result[cid] = {"role": None, "flex": [], "locked": False, "detail": "Lane unresolved."}
                continue
            role = plans[0][cid]
            eligible = {plan[cid] for plan in plans}
            flex = [r for r in ROLES if r in eligible and r != role]
            counts = self.archive.get(cid, {})
            sample = ", ".join(f"{r} {counts[r]}" for r in [role, *flex] if counts.get(r))
            detail = "Inferred GRID lanes · " + sample if sample else "Estimated from champion roles."
            result[cid] = {"role": role, "flex": flex, "locked": not flex, "detail": detail}
        return result


def composition_profile(picks):
    picks = set(picks)
    profiles = []
    if len(picks & POKE) >= 2:
        profiles.append("Poke / siege")
    if len(picks & DIVE) >= 2:
        profiles.append("Dive")
    protection = len(picks & PEEL)
    if picks & HYPERCARRY and protection >= 2:
        profiles.append("Protect the hypercarry" if protection < 4 else "Hypercarry + four protectors")
    if protection >= 2:
        profiles.append("Peel / disengage")
    if picks & SIDE_PRESSURE and len(picks & WAVE_CLEAR) >= 1:
        profiles.append("Side-lane pressure")
    return profiles


# Ban bonus for removing a counter to our first, second and third pick to protect.
PROTECT_POINTS = (.45, .35, .25)


class DraftStrategy:
    def __init__(self, catalog, data, config, ours, theirs, available, *, primary_only=False):
        self.catalog, self.data = catalog, data
        self.ours, self.theirs = tuple(ours), tuple(theirs)
        self.available = available
        patch = config.get("patch", "")
        self.ally = RolePlans(catalog, data, config["team"], patch)
        self.enemy = RolePlans(catalog, data, config["opponent"], patch)
        self.team_name = config["team"]
        # Lane swaps may use a lane pros play that this team has not; the swap text then says so.
        self.swaps = RolePlans(catalog, data, config["team"], patch, team_lanes=False)
        self.ally_tags = self.ally.tags(ours)
        self.swap_tags = self.swaps.tags(ours)
        self.enemy_tags = self.enemy.tags(theirs)
        self.enemy_plans = self.enemy.plans(theirs)
        ally_plans = self.ally.plans(ours)
        self.ally_plan = ally_plans[0] if ally_plans else {}
        self.enemy_plan = self.enemy_plans[0] if self.enemy_plans else {}
        self.primary_only = primary_only
        self.planned = config.get("plannedPicks", ())
        self.pool_by_role = {role: [cid for cid in available if self.enemy.team.get(cid, {}).get(role, 0) >= 2]
                             for role in ROLES}
        # The lane each flex plan puts its champion in, for reads that check that lane's matchups and player.
        self.flex_roles = {}

    def usual_role(self, cid):
        return self.ally_plan.get(cid) or self.ally.primary(cid)

    def primary_fits(self, cid):
        role = self.usual_role(cid)
        return bool(role and len(self.ally_plan) == len(self.ours) and role not in self.ally_plan.values())

    def lane(self, cid, opposing, role):
        if role not in LANES or cid == opposing:
            return 0.0, 0
        gold, n = self.data.get("lane", {}).get(f"{role}|{ordered_pair(cid, opposing)}", (0, 0))
        if n < 5:
            return 0.0, 0
        return gold / n * (1 if cid < opposing else -1), n

    def revealed_counter(self, cid, role):
        possibilities = [(gold, n, enemy) for enemy, tag in self.enemy_tags.items()
                         if role in [tag["role"], *tag["flex"]]
                         for gold, n in (self.lane(cid, enemy, role),) if n]
        return min(possibilities, default=(0.0, 0, ""))

    def name(self, cid):
        return self.catalog.name(cid)

    def lane_swap(self, cid):
        """The best swap that puts `cid` in a locked ally's lane and moves that ally away from a revealed
        counter. Any lane pros play counts; one this team has not played carries a warning."""
        pivots = []
        for ally, tag in self.ally_tags.items():
            old = tag["role"]
            if not old:
                continue
            threat, n, counter = self.revealed_counter(ally, old)
            if threat > -220:
                continue
            for plan in self.swaps.plans((*self.ours, cid)):
                new = plan[ally]
                if plan[cid] != old or new == old or new not in self.swap_tags[ally]["flex"]:
                    continue
                if self.primary_only and any(plan[c] != self.ally_plan[c] for c in self.ours if c != ally):
                    continue
                own_gold, _, _ = self.revealed_counter(ally, new)
                replacement, replacement_n, _ = self.revealed_counter(cid, old)
                if min(own_gold, replacement) <= threat + 100:
                    continue
                points = .43 if replacement_n else .25
                detail = (f"Put {self.name(cid)} {old} and move {self.name(ally)} {new} to dodge "
                          f"{self.name(counter)}. {self.name(ally)} averaged {threat:+.0f} gold at 15 in "
                          f"{n} inferred {old} matchups.")
                summary = (f"{self.name(cid)} takes {old} and {self.name(ally)} moves {new}, dodging "
                           f"{self.name(counter)} ({self.name(ally)} {threat:+.0f} gold at 15 in {n} {old} games).")
                if not replacement_n:
                    detail += " The replacement matchup has limited GRID evidence."
                    summary += f" Little GRID data on {self.name(cid)} into {self.name(counter)}."
                # A lane pros play but this team has not is still worth showing, with the risk stated and
                # a little less weight than a swap the team has practised.
                unplayed = [f"{self.name(champ)} {lane}" for champ, lane in ((ally, new), (cid, old))
                            if lane not in self.ally.roles(champ)]
                warning = f"{self.team_name} hasn't played {' or '.join(unplayed)} in GRID games." if unplayed else ""
                if unplayed:
                    points -= .1
                    detail += " " + warning
                pivots.append({**reason("Flex away from counter", detail, points, summary), "role": old,
                               "unplayed": warning})
        return max(pivots, key=lambda row: row["points"], default=None)

    def pick(self, cid):
        plans = self.ally.plans((*self.ours, cid))
        swap = self.lane_swap(cid)
        if not plans:
            # The team's usual lanes cannot seat it, but a lane swap still may.
            return [swap] if swap else []
        preferred = plans[0][cid]
        flex = [role for role in ROLES if role != preferred and any(p[cid] == role for p in plans)]
        results = [swap] if swap else []
        if flex:
            counts = self.ally.archive.get(cid, {})
            detail = f"Projects {self.name(cid)} to {preferred}, with {' / '.join(flex)} available."
            samples = ", ".join(f"{role} {counts[role]}" for role in [preferred, *flex] if counts.get(role))
            if samples:
                detail += f" Inferred GRID role counts · {samples}."
            points = .14 if all(counts.get(role, 0) >= 2 for role in [preferred, *flex]) else 0.0
            results.append(reason("Flex lanes", detail, points, detail))

        main_role = self.usual_role(cid) if self.primary_only else preferred
        revealed = main_role in self.enemy_plan.values() if self.primary_only else self.theirs_with_role(main_role)
        if main_role in LANES and not revealed:
            threats = [(gold, n, enemy) for enemy in self.pool_by_role[main_role] if enemy != cid
                       for gold, n in (self.lane(cid, enemy, main_role),) if n and gold <= -250]
            if threats:
                gold, n, counter = min(threats)
                detail = (f"{self.name(counter)} is a played {main_role} reply. "
                          f"{self.name(cid)} averaged {gold:+.0f} gold at 15 in {n} inferred meetings.")
                summary = f"{self.name(counter)} can answer it in {main_role}: {gold:+.0f} gold at 15 ({n} games)."
                if flex and not self.primary_only:
                    detail += f" Keep {' / '.join(flex)} open as a fallback."
                    summary += f" Keep {' / '.join(flex)} open as a fallback."
                results.append(reason("Blind-pick risk", detail, -.28 if not flex else -.12, summary))
        support = self.low_support(cid, main_role)
        if support:
            results.append(support)
        results.extend(self.comp_pick(cid))
        return results

    def flex_plan(self, cid, reasons):
        """Offer a distinct, feasible alternative to the usual lineup."""
        usual = self.usual_role(cid)
        if not usual or len(self.ally_plan) != len(self.ours):
            return None
        pivot = next((row for row in reasons if row["label"] == "Flex away from counter"), None)
        if pivot:
            self.flex_roles[cid] = pivot["role"]
            return 2, pivot["summary"]
        for plan in self.ally.plans((*self.ours, cid)):
            role = plan[cid]
            # Without a counter to dodge, moving a locked champion has no stated benefit; only the dodge
            # above may move one. Offer the champion in another lane it has played instead.
            if role == usual or any(plan[champ] != self.ally_plan[champ] for champ in self.ours):
                continue
            if self.ally.archive.get(cid, {}).get(role, 0) < 2:
                continue
            self.flex_roles[cid] = role
            return int(not self.primary_fits(cid)), f"Play {self.name(cid)} {role}. Their usual lane is {usual}."
        return None

    def theirs_with_role(self, role):
        return bool(self.enemy_plans) and all(role in plan.values() for plan in self.enemy_plans)

    def low_support(self, cid, role):
        if detail := low_support_detail(self.data, cid, role, self.name(cid)):
            gold, n, held = self.data["lowSupport"][f"{role}|{cid}"]
            return reason("Holds lane alone", detail, .18,
                          f"Within 350 gold at 8–9 min without jungle help in {held}/{n} {role} games.")

    def comp_pick(self, cid):
        allies, rivals = set(self.ours), set(self.theirs)
        entries = []
        for group, condition, label, detail in (
            (PEEL, (rivals & DIVE and allies & HYPERCARRY) or len(rivals & DIVE) >= 2,
             "Peel against dive", "Adds peel when the opposing draft can jump onto your carries."),
            (DIVE, len(rivals & POKE) >= 2 and not allies & DIVE,
             "Reach against poke", "Adds a way to get onto the opposing poke champions."),
            (WAVE_CLEAR, len(rivals & POKE) >= 2 and not allies & WAVE_CLEAR,
             "Hold against siege", "Adds waveclear when the opposing draft can pressure towers from range."),
            (POKE, len(allies & POKE) == 1 and len(rivals & DIVE) < 2,
             "Poke / siege", "Adds a second ranged threat for pressuring towers and objective entrances."),
            (PEEL, bool(allies & HYPERCARRY) and len(allies & PEEL) < 3,
             "Protect the hypercarry", "Adds protection for the carry already drafted."),
            (SIDE_PRESSURE, bool(allies & WAVE_CLEAR) and not allies & SIDE_PRESSURE,
             "Side-lane pressure", "Offers a split-push threat while the team can clear waves."),
        ):
            if cid in group and condition:
                entries.append(reason(label, detail + " Champion-kit heuristic.", .19, detail))
        return entries[:2]

    def ban(self, cid):
        entries = []
        protected = {ally: [tag["role"]] for ally, tag in self.ally_tags.items() if tag["locked"]}
        # Our revealed picks weigh the same as the first pick to protect. Later ones weigh less.
        weights = dict.fromkeys(protected, PROTECT_POINTS[0])
        planned = [pick for pick in self.planned if pick in self.available and pick not in protected]
        for pick, points in zip(planned, PROTECT_POINTS):
            plans = self.ally.plans((*self.ours, pick))
            if plans:
                protected[pick], weights[pick] = [plans[0][pick]], points
        threats = [(gold, n, ally, role) for ally, roles in protected.items() for role in roles
                   if role in self.enemy.roles(cid) for gold, n in (self.lane(ally, cid, role),) if gold <= -240]
        if threats:
            # Explain the ban with the highest pick on the list, then with the revealed pick it hurts most.
            gold, n, ally, role = min(threats, key=lambda threat: (
                planned.index(threat[2]) if threat[2] in planned else len(planned), threat[0]))
            # The phase ranking scores protected picks only, so revealed picks must not raise their bonus there.
            points = max((weights[threat[2]] for threat in threats if threat[2] in planned or not self.primary_only),
                         default=PROTECT_POINTS[0])
            detail = (f"Protects {self.name(ally)} {role} from {self.name(cid)}. "
                      f"{self.name(ally)} averaged {gold:+.0f} gold at 15 in {n} inferred matchups.")
            entries.append({**reason("Protect the pick", detail, points, detail),
                            "protectsPlannedPick": ally in planned})
        for role, pool in self.pool_by_role.items():
            if not self.theirs or cid not in pool or len(pool) > 4 or self.theirs_with_role(role):
                continue
            backups = ", ".join(sorted(self.name(p) for p in pool if p != cid)) or "none with repeated team usage"
            detail = (f"Cuts the opponent’s available {role} pool with repeated team usage "
                      f"from {len(pool)} to {len(pool) - 1}. Remaining · {backups}.")
            entries.append(reason("Squeeze the role pool", detail, .38 if len(pool) <= 3 else .25, detail))
            break
        if cid in PEEL and len(set(self.ours) & DIVE) >= 2 and self.enemy.team.get(cid):
            detail = "Removes a practiced peel option against the dive comp you are building."
            entries.append(reason("Deny an answer to dive", detail + " Champion-kit heuristic.", .2, detail))
        return entries


def low_support_detail(data, cid, role, name):
    gold, n, held = data.get("lowSupport", {}).get(f"{role}|{cid}", (0, 0, 0))
    if n < 6 or held / n < .65 or gold / n < -180:
        return ""
    return (f"{name} was at most 350 gold behind in {held}/{n} inferred {role} samples around "
            f"minutes 8–9 with low allied jungle proximity ({gold / n:+.0f} gold on average).")
