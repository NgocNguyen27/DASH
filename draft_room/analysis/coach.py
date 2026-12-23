"""Combine tournament legality, local team history, and draft heuristics."""

from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass, field
from heapq import nsmallest
from itertools import islice

from draft_room.analysis.coaching import live_plans, opponent_view, predictions, previews
from draft_room.analysis.draft_score import balance, draft_factors, factor_drivers, pick_rate, role_assignments, role_coverage
from draft_room.analysis.draft_strategy import DraftStrategy, RolePlans, composition_profile, low_support_detail
from draft_room.analysis import preference, prep
from draft_room.analysis.duo_priority import DuoPlanner
from draft_room.analysis.execution import projected_read, score_strengths
from draft_room.analysis.fearless_strategy import evaluate_fearless, future_games
from draft_room.analysis.later_picks import later_pick_effects, later_pick_points
from draft_room.analysis.macro_strategy import analyze_macro
from draft_room.analysis.match_model import grid_matchup, sigmoid
from draft_room.analysis.pick_priority import PickPriority
from draft_room.analysis.ranking_policy import (LATER_NET, LEGACY, SHORTLIST_SCALE, SHORTLIST_SIZE, final_weights,
                            raw_scouting, scout_score,
                            projections_affect_rank,
                            rank_components, rank_key,
                            scout_breakdown, shortlist_priority)
from draft_room.analysis.rotation import rotation_lines
from draft_room.analysis.shortlist import contextual_roots, context_bonus
from draft_room.analysis.phase_weights import PHASE_WEIGHTS, UNIT, adjustment
from draft_room.analysis.strategic import attach_evidence
from draft_room.analysis.recommend_evidence import CATEGORIES, Scouting, evidence_points, reason, record_text, win_rate
from draft_room.domain.champions import CARRY, COMPOSITION_TRAITS, ENGAGE, FRONTLINE, MAGIC, PAIRINGS, ROLES
from draft_room.domain.state import ACTIONS, blocked, choice_turn, finished, next_move, other, schedule
from draft_room.grid.history import analytics_history

FLEX_REASON_LABELS = {"Flex lanes", "Flex away from counter"}
SHOWN_DENIALS = 2
# Projected win-chance points a plain flex must add over the best main card to earn the optional slot.
FLEX_EDGE = .5
# Weight the greedy line most heavily and vary a few absolute draft slots to
# represent uncertainty when two candidates are close.
PROJECTION_LINES = ((None, .6), (1, .2), (3, .2))
PARTNERS = {}
for _pair in PAIRINGS:
    _a, _b = tuple(_pair)
    PARTNERS.setdefault(_a, set()).add(_b)
    PARTNERS.setdefault(_b, set()).add(_a)


def coverage(picks, catalog):
    return role_coverage(role_assignments(picks, catalog))


def team_picks(state, side):
    return [move["id"] for move in state["actions"]
            if move["kind"] == "pick" and move["side"] == side]


def ranked(kind, choices, ours, theirs, home, enemy, comfort, catalog, limit=3, scouting=None, trace=False,
           include_all=False, policy=None, pick_priority=None, duo_planner=None, strategy=None, only=None):
    """Score legal options. `only` scores one champion against the full legal pool."""
    recovery =kind == "pick" and strategy and strategy.primary_only and not strategy.ally_plan and bool(ours)
    ally_roles = role_assignments(ours, catalog, role_lookup=strategy.ally.roles if recovery else None)
    filled = role_coverage(ally_roles)
    roles_that_add_coverage = set().union(*(set(ROLES) - assignment for assignment in ally_roles
                                            if len(assignment) == len(filled)))
    enemy_roles = coverage(theirs, catalog) if kind == "ban" else set()
    needs_engage = not set(theirs) & ENGAGE
    composition_gaps = [(group, bonus, detail) for group, bonus, detail in (
        (ENGAGE, 11, "Adds engage."), (FRONTLINE, 6, "Adds frontline."),
        (MAGIC, 6, "Adds magic damage."), (CARRY, 6, "Adds sustained or physical damage."),
    ) if not set(ours) & group]
    candidates = []
    available = [row["id"] for row in choices]
    for row in choices:
        cid, roles = row["id"], row["roles"]
        if only is not None and cid != only:
            continue
        op_count, home_count = enemy["picks"][cid], home["picks"][cid]
        op_bans = enemy["bans"][cid]
        enemy_rate = pick_rate(cid, enemy)
        our_rate = pick_rate(cid, home)
        reasons = []
        shortlist = []
        pairing = next((PAIRINGS[frozenset((cid, ally))] for ally in ours if frozenset((cid, ally)) in PAIRINGS), None)
        primary_lane = None
        if kind == "ban":
            score = 70 * enemy_rate - 45 * our_rate - (24 if cid in comfort else 0)
            if trace:
                shortlist.extend((reason("Opponent pick priority", f"{op_count}/{enemy['games']} sampled games.", 70 * enemy_rate),
                                  reason("Our pick priority", f"{home_count}/{home['games']} sampled games.", -45 * our_rate)))
            if trace and cid in comfort:
                shortlist.append(reason("Our comfort", "Banning it removes a configured comfort pick.", -24))
            if op_count:
                reasons.append(f"Opponent picked this champion in {op_count}/{enemy['games']} sampled games.")
            pairing = next((PAIRINGS[frozenset((cid, rival))] for rival in theirs if frozenset((cid, rival)) in PAIRINGS), None)
            if pairing:
                score += 27
                reasons.append(f"Deny a known pairing. {pairing}")
                if trace:
                    shortlist.append(reason("Known pairing", pairing, 27))
            if cid in ENGAGE and needs_engage:
                score += 7
                reasons.append("Takes a reliable engage option away from an opponent with no known engage yet.")
                if trace:
                    shortlist.append(reason("Engage denial", reasons[-1], 7))
            if len(roles) == 1 and roles[0] in enemy_roles and not pairing:
                score -= 10
                if trace:
                    shortlist.append(reason("Role already covered", "Opponent has a pick covering this role.", -10))
        else:
            if strategy:
                primary_lane = strategy.usual_role(cid) if strategy.primary_only else None
                roles = [primary_lane] if primary_lane and not recovery else list(strategy.ally.roles(cid))
            score = 50 * our_rate + 17 * enemy_rate
            if trace:
                shortlist.extend((reason("Our pick priority", f"{home_count}/{home['games']} sampled games.", 50 * our_rate),
                                  reason("Opponent pick priority", f"{op_count}/{enemy['games']} sampled games.", 17 * enemy_rate)))
            if cid in comfort:
                score += 24
                reasons.append("On your configured comfort list.")
                if trace:
                    shortlist.append(reason("Our comfort", reasons[-1], 24))
            if home_count:
                reasons.append(f"Your team picked this champion in {home_count}/{home['games']} sampled games.")
            available_roles = [role for role in roles if role not in filled]
            if strategy and not recovery:
                fits = (strategy.primary_fits(cid) if strategy.primary_only
                        else bool(strategy.ally.plans((*ours, cid))))
            else:
                improving_roles = roles_that_add_coverage.intersection(roles)
                fits = bool(improving_roles)
                if recovery and primary_lane not in improving_roles:
                    primary_lane = next((role for role in ROLES if role in improving_roles), None)
            if fits:
                score += 19
                reasons.append("Fits an open role" + (f" ({' / '.join(available_roles)})." if available_roles else " through a flex assignment."))
                if trace:
                    shortlist.append(reason("Open role", reasons[-1], 19))
            elif roles:
                score -= 25
                if trace:
                    shortlist.append(reason("Role overlap", "No additional role coverage.", -25))
            for group, bonus, detail in composition_gaps:
                if cid in group:
                    score += bonus
                    reasons.append(detail)
                    if trace:
                        shortlist.append(reason("Composition fit", detail, bonus))
            if pairing:
                score += 18
                reasons.append(pairing)
                if trace:
                    shortlist.append(reason("Known pairing", pairing, 18))
        evidence = scouting.evaluate(cid, kind, ours, theirs, available) if scouting else []
        if scouting and policy is not None:
            evidence, weighted = scout_breakdown(evidence, policy["scouting"])
        else:
            weighted = evidence_points(evidence)
        stage_reasons = pick_priority.evaluate(cid) if pick_priority else []
        stage_points = evidence_points(stage_reasons) if stage_reasons else 0.0
        duo_reasons = duo_planner.evaluate(cid) if duo_planner else []
        duo_points = evidence_points(duo_reasons) if duo_reasons else 0.0
        strategy_reasons = (strategy.pick(cid) if kind == "pick" else strategy.ban(cid)) if strategy else []
        if strategy and strategy.primary_only:
            for entry in strategy_reasons:
                if (entry["label"] != "Holds lane alone"
                        and not entry.get("protectsPlannedPick") and entry["points"]):
                    entry.update(rawPoints=entry["points"], points=0.0, weight=0)
        raw_strategy = evidence_points(strategy_reasons)
        strategy_points = min(.9, max(-.9, raw_strategy))
        if strategy_points != raw_strategy:
            strategy_reasons.append(reason("Strategy adjustment limit", "Caps the new strategy signals.",
                                           round(strategy_points - raw_strategy, 3)))
        strategy_reasons.sort(key=lambda entry: entry["label"] in FLEX_REASON_LABELS)
        flex_plan = (strategy.flex_plan(cid, strategy_reasons)
                     if kind == "pick" and strategy and strategy.primary_only else None)
        primary_fit = kind != "pick" or not strategy or not strategy.primary_only or fits
        if (include_all or reasons or weighted or stage_points > 0 or duo_points > 0 or strategy_points > 0
                or (not primary_fit and flex_plan)):
            candidates.append({"id": cid, "kind": kind, "score": score, "reasons": reasons,
                               "stageReasons": stage_reasons, "stagePoints": stage_points,
                               "duoReasons": duo_reasons, "duoPoints": duo_points,
                               "strategyReasons": strategy_reasons, "strategyPoints": strategy_points,
                               "primaryFit": primary_fit, "flexPlan": flex_plan,
                               "flexRole": strategy.flex_roles.get(cid) if flex_plan else None,
                               "primaryLane": primary_lane if primary_fit else None,
                               "roleConflict": bool(recovery),
                               "shortlistReasons": [row for row in shortlist if row["points"]],
                               "scoutingReasons": evidence, "scoutingPoints": weighted,
                               "opponentPicks": op_count, "opponentBans": op_bans, "opponentGames": enemy["games"],
                               "banGames": enemy["ban_games"]})
    return sorted(candidates, key=lambda item: (-recommendation_priority(item),
                                                catalog.name(item["id"])))[:limit]


def recommendation_priority(row):
    return shortlist_priority(row["score"], row["scoutingPoints"] + row["stagePoints"]
                              + row["duoPoints"] + row.get("strategyPoints", 0))


def untested_swap(row):
    """Whether the row's lane swap uses a lane the team has not played."""
    return any(entry.get("unplayed") for entry in row.get("strategyReasons") or []
               if entry["label"] == "Flex away from counter")


def flex_candidates(rows):
    alternatives = []
    for row in rows:
        if option := row["flexPlan"]:
            priority, detail = option
            alternatives.append((priority, row, detail))
    # A swap the team has played comes before one it has not; otherwise keep the ranking order.
    return sorted(alternatives, key=lambda item: (-item[0], untested_swap(item[1])))


def legal_choices(state, catalog):
    unavailable = blocked(state, catalog)
    return [row for row in catalog.rows if row["id"] not in unavailable]


def projection_order(kind, rows, ours, theirs, home, enemy, comfort, catalog, limit=None):
    """Return the ids ranked() orders first without scouting, policy or strategy inputs.

    Draft projections only need this ordering, so this skips building reasons and evidence.
    It must stay in step with the score terms and inclusion rule of ranked().
    """
    keyed = []
    if kind == "ban":
        enemy_roles = coverage(theirs, catalog)
        rivals = set(theirs)
        needs_engage = not rivals & ENGAGE
        for row in rows:
            cid, roles = row["id"], row["roles"]
            score = 70 * pick_rate(cid, enemy) - 45 * pick_rate(cid, home) - (24 if cid in comfort else 0)
            pairing = not rivals.isdisjoint(PARTNERS.get(cid, ()))
            if pairing:
                score += 27
            engage = cid in ENGAGE and needs_engage
            if engage:
                score += 7
            if len(roles) == 1 and roles[0] in enemy_roles and not pairing:
                score -= 10
            if enemy["picks"][cid] or pairing or engage:
                keyed.append((-score, catalog.name(cid), cid))
    else:
        ally_roles = role_assignments(ours, catalog)
        filled = role_coverage(ally_roles)
        adds = set().union(*(set(ROLES) - assignment for assignment in ally_roles
                             if len(assignment) == len(filled)))
        allies = set(ours)
        gaps = [(group, bonus) for group, bonus in ((ENGAGE, 11), (FRONTLINE, 6), (MAGIC, 6), (CARRY, 6))
                if not allies & group]
        for row in rows:
            cid, roles = row["id"], row["roles"]
            score = 50 * pick_rate(cid, home) + 17 * pick_rate(cid, enemy)
            comfortable = cid in comfort
            if comfortable:
                score += 24
            fits = not adds.isdisjoint(roles)
            if fits:
                score += 19
            elif roles:
                score -= 25
            gap = False
            for group, bonus in gaps:
                if cid in group:
                    score += bonus
                    gap = True
            pairing = not allies.isdisjoint(PARTNERS.get(cid, ()))
            if pairing:
                score += 18
            if comfortable or home["picks"][cid] or fits or gap or pairing:
                keyed.append((-score, catalog.name(cid), cid))
    ordered = sorted(keyed) if limit is None else nsmallest(limit, keyed)
    return [cid for _, _, cid in ordered]


def complete_draft(state, catalog, home, enemy, *, until=None, forced=None, alternate_slot=None, projection_cache=None):
    config = state["config"]
    our_side = config["side"]
    order = schedule(config["first"])
    actions = list(state["actions"])
    starting_slot = len(actions)
    banned = set(blocked(state, catalog))
    picks = {side: team_picks(state, side) for side in (our_side, other(our_side))}
    for index in range(starting_slot, len(order) if until is None else until):
        turn = order[index]
        side = turn["side"]
        kind = turn["kind"]
        choices = [row for row in catalog.rows if row["id"] not in banned]
        picks_left = sum(step["kind"] == "pick" for step in order[index:])
        if forced is not None and index == starting_slot:
            champion = forced
        elif kind == "ban" and len(choices) <= picks_left:
            champion = None
        elif not choices:
            break
        else:
            history, rival_history = (home, enemy) if side == our_side else (enemy, home)
            comfort = config["comfort"] if side == our_side else ()
            alternate = alternate_slot is not None and index % 4 == alternate_slot
            wanted = 2 if alternate else 1
            if projection_cache is None:
                options = projection_order(kind, choices, picks[side], picks[other(side)], history, rival_history,
                                           comfort, catalog, limit=wanted)
            else:
                # Plain projection scores are independent of which other champions
                # remain legal, so one ordering of the whole roster serves every
                # projection that reaches the same picks for the same histories.
                key = (kind, side == our_side, tuple(picks[side]), tuple(picks[other(side)]),
                       id(history), id(rival_history), tuple(comfort))
                ordered = projection_cache.get(key)
                if ordered is None:
                    ordered = projection_cache[key] = projection_order(
                        kind, catalog.rows, picks[side], picks[other(side)], history, rival_history, comfort, catalog)
                options = list(islice((cid for cid in ordered if cid not in banned), wanted))
            if options:
                champion = options[1 if alternate and len(options) > 1 else 0]
            else:
                champion = choices[0]["id"]
        actions.append({**turn, "id": champion})
        if champion:
            banned.add(champion)
            if kind == "pick":
                picks[side].append(champion)
    return {**state, "actions": actions}


def scoring_factors(state, catalog, home, enemy, matchup):
    config = state["config"]
    our_side = config["side"]
    picks = {side: [] for side in (our_side, other(our_side))}
    bans = {side: [] for side in picks}
    for move in state["actions"]:
        if move["id"]:
            (picks if move["kind"] == "pick" else bans)[move["side"]].append(move["id"])
    ours, theirs = picks[our_side], picks[other(our_side)]
    factors = draft_factors(ours, theirs, bans[our_side], bans[other(our_side)], home, enemy,
                            () if matchup else config["comfort"], catalog)
    return matchup.draft_contributions(factors, ours, theirs) if matchup else factors


def share(total, matchup):
    return 100 * sigmoid(total) if matchup else min(95.0, max(5.0, 50 + total))


def score_balance(factors, matchup):
    if not matchup:
        return balance(factors)
    ours = round(share(sum(factors.values()), matchup), 1)
    return {"ours": ours, "opponent": round(100 - ours, 1)}


def swing_drivers(before, after, matchup):
    start, end = sum(before.values()), sum(after.values())
    shift = end - start
    if abs(shift) > 1e-8:
        scale = (share(end, matchup) - share(start, matchup)) / shift
    else:
        scale = (share(start + 1e-5, matchup) - share(start - 1e-5, matchup)) / 2e-5
    return factor_drivers({key: scale * (after[key] - base) for key, base in before.items()}, len(before))


def score_drivers(factors, matchup, count=2):
    if matchup:
        total = sum(factors.values())
        factors = {label: 100 * (sigmoid(total) - sigmoid(total - value))
                   for label, value in factors.items()}
    return factor_drivers(factors, count)


def projected_factors(state, catalog, home, enemy, matchup, projection_cache=None):
    order_length = len(schedule(state["config"]["first"]))
    if len(state["actions"]) == order_length:
        return scoring_factors(state, catalog, home, enemy, matchup), True, dict.fromkeys(
            (move["id"] for move in state["actions"] if move["kind"] == "pick"), 1.0)
    average = {}
    locks = {}
    full = True
    for alternate_slot, weight in PROJECTION_LINES:
        completed = complete_draft(state, catalog, home, enemy, alternate_slot=alternate_slot,
                                   projection_cache=projection_cache)
        full &= len(completed["actions"]) == order_length
        for move in completed["actions"]:
            if move["kind"] == "pick":
                cid = move["id"]
                locks[cid] = locks.get(cid, 0.0) + weight
        for label, points in scoring_factors(completed, catalog, home, enemy, matchup).items():
            average[label] = average.get(label, 0.0) + weight * points
    return average, full, locks


def opponent_pick_chances(state, catalog, home, enemy, after, projection_cache=None):
    side = other(state["config"]["side"])
    chances = {}
    for alternate_slot, weight in PROJECTION_LINES:
        completed = complete_draft(state, catalog, home, enemy, alternate_slot=alternate_slot,
                                   projection_cache=projection_cache)
        for move in completed["actions"][after + 1:]:
            if move["side"] == side and move["kind"] == "pick" and move["id"]:
                chances[move["id"]] = chances.get(move["id"], 0.0) + weight
    return chances


def names(items):
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


# Team names, not "our" and "them": the same text appears on the opponent's cards, read from their side.
FEARLESS_EFFECTS = {"deny": "takes {names} away from {opponent}", "spend": "uses up {team}'s {names}",
                    "keep": "keeps {names} open for {team}", "leave": "leaves {names} open for {opponent}"}


def series_reasons(row, config):
    """One card line per effect instead of a line per projected champion."""
    result = []
    later = [entry for entry in row.get("laterPickReasons", []) if entry.get("champion")]
    denied = [entry["summary"] for entry in later if entry["rawPoints"] > 0][:SHOWN_DENIALS]
    exposed = [entry["summary"] for entry in later if entry["rawPoints"] < 0][:SHOWN_DENIALS]
    if denied or exposed:
        text = " ".join(filter(None, (denied and f"Could deny {names(denied)} in this game.",
                                      exposed and f"Exposed to {names(exposed)}.")))
        result.append({"label": "Later pick effect", "text": text, "context": not row.get("laterRankPoints")})
    groups = {}
    for entry in [entry for entry in row["fearlessReasons"]
                  if entry.get("effect") and entry.get("rawPoints", entry["points"])][:3]:
        groups.setdefault(entry["effect"], []).append(entry["summary"])
    # Gains and costs on separate lines: one line mixing both is hard to read at a glance.
    for label, effects in (("Fearless gain", ("deny", "keep")), ("Fearless cost", ("spend", "leave"))):
        parts = [FEARLESS_EFFECTS[effect].format(names=names(groups[effect]), team=config["team"],
                                                 opponent=config["opponent"])
                 for effect in effects if effect in groups]
        if parts:
            result.append({"label": label, "text": f"Later games: {'; '.join(parts)}.",
                           "context": not row.get("fearlessPoints")})
    return result


def weighted_later(rows, total, weight):
    weighted = [{**entry, "rawPoints": entry["points"], "points": round(entry["points"] * weight, 3),
                 "weight": weight} for entry in rows]
    raw = round(sum(entry["points"] for entry in rows), 3)
    if raw != total:
        weighted.append(reason("Later pick limit", "Caps the combined later-pick adjustment.",
                               round((total - raw) * weight, 3)))
    return weighted


def weighted_fearless(rows, weight):
    running = 0.0
    weighted = []
    for row in rows:
        next_total = round(running + row["points"], 3)
        points = round(round(next_total * weight, 3) - round(running * weight, 3), 3)
        weighted.append({**row, "points": points, "weight": weight, "rawPoints": row["points"]})
        running = next_total
    return weighted


def recommendation_tagline(row, scouting, home, enemy, config, catalog):
    """Summarize one well-supported reason without repeating the numerical evidence."""
    cid = row["id"]
    pick = row["kind"] == "pick"
    team = config["team"]
    if row.get("roleConflict"):
        return "Check the lane assignments before locking this in."
    if row.get("optionalFlex"):
        return f"Keeps {team}'s lane assignments flexible."
    if pick and row.get("preferenceNeeds"):
        # The coach asked for this plan; say so first when the pick builds it.
        return f"Builds {config['preferredComposition']}: adds {row['preferenceNeeds'][0]}."
    if not pick and row.get("preferenceNeeds"):
        return f"Clears the way for {config['preferredComposition']}: removes {row['preferenceNeeds'][0]}."
    if row.get("offPlanBest"):
        return f"The engine's top {row['kind']} without {config['preferredComposition']}."
    if pick:
        matchups = [entry for entry in row["stageReasons"] if entry.get("rival") and entry["points"] >= .12]
        if matchups:
            rival = max(matchups, key=lambda entry: entry["points"])["rival"]
            return f"Favorable lane matchup into {catalog.name(rival)}."
        if any(entry["label"] == "Our comfort" for entry in row["shortlistReasons"]):
            return f"One of {team}'s designated comfort picks."
    # The draft-history forecast is usually the largest ranking term; say so when it leads.
    # With plain phase weights the top two forecast ranks add about 0.85 and 0.65 points.
    if row.get("contextRank") and row["contextRank"] <= 2 and row.get("contextPoints", 0) >= .6:
        return (f"The {'most' if row['contextRank'] == 1 else 'second most'} likely {row['kind']} here, "
                f"from pro drafts and both teams' habits.")
    sample = home if pick else enemy
    count = sample["picks"].get(cid, 0)
    if count >= 3 and count / max(1, sample["games"]) >= .12:
        return f"A familiar pick for {team}." if pick else f"Takes away a familiar pick from {config['opponent']}."
    if scouting:
        actor = config["team" if pick else "opponent"].casefold()
        record = scouting.record(actor, cid)
        if record[1] >= 8 and win_rate(record) >= max(.60, win_rate(scouting.total(actor)) + .05):
            return (f"{team} has a strong record on this pick." if pick
                    else f"Denies a pick {config['opponent']} wins with often.")
        archive = scouting.record("*", cid)
        if archive[1] >= 12 and win_rate(archive) >= .60:
            return "High historical win rate across GRID." if pick else "Denies a champion with a high historical win rate."
    if any(entry["label"] == "Composition" for entry in row["cardReasons"]):
        return f"Adds a tool {team}'s composition is missing."
    if any(entry["label"] == "Engage denial" for entry in row["cardReasons"]):
        return "Takes away a reliable engage option."
    if row["draftDelta"] is not None and row["draftDelta"] > 0:
        return f"Improves {team}'s projected draft."
    return "Scouting support is limited for this option."


def continuation_points(row):
    """The multi-turn adjustment left after the forecast, demand, package and strategy-signal parts."""
    return (row.get("rotationPoints", 0.) - row.get("signalPoints", 0.) - row.get("package", {}).get("points", 0.)
            - row.get("contextPoints", 0.) - row.get("demandPoints", 0.))


def recommendation_reasons(row, scouting, home, enemy, config):
    """Show distinct sources of value rather than routine role eligibility."""
    entries = []

    def add(label, text, context=False):
        if not any(item["text"] == text for item in entries):
            entries.append({"label": label, "text": text, "context": context})

    cid = row["id"]
    pick = row["kind"] == "pick"
    if row.get("roleConflict"):
        add("Unresolved roles", "The current lane assignments need review.", True)
    # First, because only the first three entries reach the card and this one is the staff's own call.
    ready = prep.readiness_text(row.get("readiness"), row["kind"])
    if ready:
        add("Readiness", ready, not row.get("readinessPoints"))
    late = row["pickStage"] == "Late pick"
    actor = config["team"] if pick else config["opponent"]
    sample = home if pick else enemy
    # Pick history prefers the configured map side; the "when open" count below covers both sides.
    source = f"recent {sample['side']}-side games" if sample.get("side") else "recent GRID games"
    count, games = sample["picks"].get(cid, 0), sample["games"]
    stages = row["stageReasons"]
    signals = row["scoutingReasons"]
    flex_reasons = []
    for entry in row["duoReasons"]:
        add(entry["label"], entry["summary"], not entry["points"])
    for entry in row["strategyReasons"]:
        if entry["label"] in FLEX_REASON_LABELS and entry.get("summary"):
            flex_reasons.append({"label": entry["label"], "text": entry["summary"], "context": not entry["points"]})
        elif entry.get("summary") and entry["label"] != "Blind-pick risk" and not row.get("optionalFlex"):
            add(entry["label"], entry["summary"], not entry["points"])
    if late:
        for entry in sorted(stages, key=lambda item: -item["points"]):
            if entry["points"] > 0 and entry.get("summary"):
                add("Lane matchup" if "lane gold" in entry["label"] else "Revealed matchup", entry["summary"])
                if len(entries) >= 2:
                    break

    comfort = next((entry for entry in row["shortlistReasons"] if entry["label"] == "Our comfort"), None)
    if pick and comfort and not ready:
        add("Comfort pick", comfort["detail"])
    if note := ((config.get("notes") or {}).get("champions") or {}).get(cid):
        add("Coach note", note, True)
    if count:
        # Shown for the coach to weigh. Ranking by it did not improve replayed bans (backtests.ban_open_rate).
        picked, available = (sample.get("open") or {}).get(cid, (0, 0))
        when_open = (f" In recent games on either side, they picked it {picked} of {available} times it was open."
                     if not pick and available else "")
        add("Team familiarity" if pick else "Opponent priority",
            f"{actor} picked it in {count}/{games} {source} ({count / games:.0%}).{when_open}")

    record = "GRID win-rate data is unavailable."
    context = True
    if scouting:
        team_record = scouting.record(actor.casefold(), cid)
        archive_record = scouting.record("*", cid)
        parts = []
        if team_record[1]:
            baseline = scouting.total(actor.casefold())
            comparison = f" vs. {win_rate(baseline):.0%} overall" if baseline[1] else ""
            small = " · small team sample" if team_record[1] < 8 else ""
            parts.append(f"{actor} · {record_text(team_record)}{comparison}{small}.")
        else:
            parts.append(f"{actor} · no recorded games on this champion.")
        if archive_record[1]:
            small = " · small sample" if archive_record[1] < 12 else ""
            parts.append(f"GRID-wide · {record_text(archive_record)}{small}.")
        else:
            parts.append("GRID-wide · no recorded games on this champion.")
        record = " ".join(parts)
        context = not any(entry["points"] for entry in stages if "win record" in entry["label"]) and not any(
            entry["points"] for entry in signals if entry.get("category") == CATEGORIES[0])
    win_reason = {"label": "Win rate", "text": record, "context": context}
    if detail := row.get("optionalFlex"):
        return [win_reason, {"label": "Flex plan", "text": detail, "context": True}]
    contest = next((entry for entry in stages if entry["label"] == "Early pick · contest"), None)
    if contest:
        add("Contested pick", contest["summary"])

    for entry in sorted(signals, key=lambda item: -item["points"]):
        if len(entries) >= 3:
            break
        if entry["points"] > 0 and entry.get("summary") and entry.get("category") != CATEGORIES[0]:
            # The late phase already supplied role-filtered matchup evidence.
            if not late or entry.get("category") not in CATEGORIES[2:]:
                add(entry["label"], entry["summary"])
    for entry in row["shortlistReasons"]:
        if len(entries) >= 3:
            break
        if entry["points"] > 0 and entry["label"] in ("Known pairing", "Engage denial"):
            add(entry["label"], "Removes a reliable engage option." if entry["label"] == "Engage denial" else entry["detail"])

    traits = [entry["detail"].removeprefix("Adds ").removesuffix(".") for entry in row["shortlistReasons"]
              if entry["label"] == "Composition fit" and entry["points"] > 0]
    if traits and len(entries) < 3:
        add("Composition", "Adds " + " and ".join(traits) + ".")
    if not entries and not late:
        add("Scouting", "The available draft evidence gives this option limited support.", True)

    result = entries[:3]
    result.insert(0 if row["pickStage"] == "Early pick" else len(result), win_reason)
    # The simulated line and the projected plan feed the multi-turn and composition terms when those are scored.
    if row.get("rotationText"):
        result.insert(1, {"label": "Possible line", "text": row["rotationText"],
                          "context": not round(continuation_points(row), 3)})
    if (read := row.get("executionRead")) and read["locks"] >= 6:
        result.insert(1, {"label": "Projected plan", "text": read["plan"] + ". " + (read["risk"] or read["strength"]),
                          "context": not row.get("compositionPoints")})
    result.extend(series_reasons(row, config))
    blind_risk = next((entry for entry in row["strategyReasons"] if entry["label"] == "Blind-pick risk"), None)
    if blind_risk:
        result.append({"label": blind_risk["label"], "text": blind_risk["summary"], "context": False})
    loss = next((entry for entry in stages if entry["label"] == "Late pick · lane gold" and entry["points"] < 0), None)
    swing = row["draftDelta"]
    if loss:
        result.append({"label": "Lane risk", "text": loss["summary"], "context": False})
    elif late and not any(entry["label"] in ("Lane matchup", "Revealed matchup") for entry in result):
        result.append({"label": "Counter evidence",
                       "text": "Limited evidence for a favorable matchup against the revealed picks.", "context": True})
    elif swing is not None and swing <= -.3:
        result.append({"label": "Trade-off", "text": f"Lowers {config['team']}'s projected win chance by {-swing:.1f} points.",
                       "context": False})
    if row.get("primaryLane") and row.get("flexPlan"):
        return result + [{"label": "Flex option", "text": row["flexPlan"][1], "context": True}]
    return result if row.get("primaryLane") else result + flex_reasons


@dataclass
class CandidateSlate:
    rows: list
    flexes: list
    policy: dict
    stage: str | None
    tuned: bool
    chances: dict = field(default_factory=dict)


def tuned_policy(kind, matchup, scouting, policies):
    return policies.get(kind) if policies and scouting and matchup else None


def recommendation_candidates(state, prefix, catalog, home, enemy, order, slot, matchup, scouting,
                              policies, role_data, *, trace=False, role_patch=None, projection_cache=None,
                              focus=None):
    config = state["config"]
    side = config["side"]
    turn = order[slot]
    tuned = tuned_policy(turn["kind"], matchup, scouting, policies)
    policy = tuned or LEGACY
    allies = team_picks(prefix, side)
    revealed = team_picks(state, other(side))
    choices = legal_choices(prefix, catalog)
    available = {row["id"] for row in choices}
    rivals = team_picks(prefix, other(side))
    role_config = config if role_patch is None else {**config, "patch": role_patch}
    strategy = DraftStrategy(catalog, role_data, role_config, allies, rivals, available,
                             primary_only=True) if role_data is not None else None
    priority = PickPriority(turn, scouting, catalog, allies, revealed, enemy, strategy)
    planner = DuoPlanner(catalog, scouting, config, order, slot, allies, revealed, available, strategy)
    arguments = (turn["kind"], choices, allies, rivals, home, enemy, config["comfort"], catalog)
    settings = dict(limit=None, scouting=scouting, trace=trace, policy=policy,
                    pick_priority=priority, duo_planner=planner, strategy=strategy)
    candidates = ranked(*arguments, **settings)
    rows = [row for row in candidates if row["primaryFit"]]
    if not rows and choices:
        rows = candidates or ranked(*arguments, **settings, include_all=True)
        for row in rows:
            row["roleConflict"] = turn["kind"] == "pick"
    if focus is not None and not any(row["id"] == focus for row in rows):
        # A champion the coach asked about competes even when the shortlist would skip it.
        extra = next((row for row in candidates if row["id"] == focus), None)
        if extra is None:
            extra = next(iter(ranked(*arguments, **settings, include_all=True, only=focus)), None)
        if extra is not None:
            rows.append(extra)
    # The coach's preferred composition for this game: picks that fill its open pieces earn rank points.
    # Bans that remove a champion breaking the plan earn smaller points the same way.
    if plan := config.get("preferredComposition", ""):
        pick = turn["kind"] == "pick"
        for row in (*rows, *candidates):
            if pick:
                pieces = preference.filled(plan, allies, row["id"])
                row["preferencePoints"], row["preferenceNeeds"] = preference.points(plan, pieces), pieces
            else:
                pieces = preference.threats(plan, row["id"])
                row["preferencePoints"], row["preferenceNeeds"] = preference.threat_points(pieces), pieces
    rows = prep.apply_readiness(rows, turn["kind"], config, focus=focus)
    candidates = prep.apply_readiness(candidates, turn["kind"], config)
    chances = {}
    if scouting and turn["kind"] == "pick":
        chances = opponent_pick_chances(prefix, catalog, home, enemy, slot, projection_cache)
        for row in (*rows, *candidates):
            row["laterEvidence"] = later_pick_effects(row, chances, scouting, catalog, config["opponent"],
                                                      net=LATER_NET)
            row["laterPoints"] = later_pick_points(row["laterEvidence"])
    return CandidateSlate(rows, flex_candidates(candidates), policy, priority.stage, bool(tuned), chances)


def project_option(prefix, cid, catalog, home, enemy, matchup, baseline, future, projection_cache=None):
    factors, full, locks = baseline
    if full:
        alternative = complete_draft(prefix, catalog, home, enemy, until=len(prefix["actions"]) + 1, forced=cid)
        after, complete, alternate_locks = projected_factors(alternative, catalog, home, enemy, matchup, projection_cache)
        if complete:
            preview = score_balance(after, matchup)
            swing = round(preview["ours"] - score_balance(factors, matchup)["ours"], 1)
            kind = alternative["actions"][-1]["kind"]
            fearless = evaluate_fearless(cid, kind, catalog, prefix["config"]["comfort"], home, enemy,
                                         locks, alternate_locks, future)
            return swing, preview, swing_drivers(factors, after, matchup), fearless
    return None, None, [], []


def rank_option(row, slate, projection):
    swing, preview, drivers, fearless = projection
    policy = slate.policy
    weights = final_weights(policy)
    if policy.get("final"):
        scout = scout_score(raw_scouting(row["scoutingReasons"]), weights)
        draft_points = round((swing or 0.0) * weights["draft"], 3)
        fit_points = round(row["score"] / SHORTLIST_SCALE * weights["fit"], 3)
        future_points = round(evidence_points(fearless) * weights["fearless"], 3)
        total = round(draft_points + fit_points + scout + future_points, 3)
    else:
        scout = row["scoutingPoints"]
        draft_points, fit_points, future_points, total = rank_components(
            swing, row["score"], scout, evidence_points(fearless), policy)
    stage, duo, strategy = (round(row[key] * weights[name], 3) for key, name in
                            (("stagePoints", "stage"), ("duoPoints", "duo"), ("strategyPoints", "strategy")))
    later_points = round(row.get("laterPoints", 0.0) * weights["later"], 3)
    return {**row, "draftDelta": swing, "projectedScore": preview, "swingDrivers": drivers,
            "fearlessReasons": weighted_fearless(fearless, weights["fearless"]), "fearlessPoints": future_points,
            "laterPickReasons": weighted_later(row.get("laterEvidence", []), row.get("laterPoints", 0.0),
                                               weights["later"]),
            "laterRankPoints": later_points, "draftRankPoints": draft_points, "fitRankPoints": fit_points,
            "scoutRankPoints": scout, "stageRankPoints": stage, "duoRankPoints": duo,
            "strategyRankPoints": strategy, "finalWeights": weights,
            "rankScore": round(round(total + stage + duo + strategy + later_points, 3)
                               + row.get("rotationPoints", 0.) + row.get("preferencePoints", 0.)
                               + row.get("readinessPoints", 0.), 3),
            "pickStage": slate.stage, "rankWeights": policy, "rankTuned": slate.tuned,
            "shortlistScale": SHORTLIST_SCALE}


def rank_recommendations(slate, catalog, project, *, shortlist_size=SHORTLIST_SIZE):
    evaluated = {row["id"]: rank_option(row, slate, project(row["id"])) for row in slate.rows[:shortlist_size]}
    options = sorted(evaluated.values(), key=lambda row: rank_key(
        row["draftDelta"], round(row["rankScore"] - row.get("rotationPoints", 0.), 3),
        recommendation_priority(row), catalog.name(row["id"])))
    # Preserve the original order on ties, exactly as in the paired replay.
    if any("rotationPoints" in row for row in options):
        options.sort(key=lambda row: (row["draftDelta"] is None, -row["rankScore"]))
    shown = with_ready_card(options, plan_cards(options))
    shown_ids = {row["id"] for row in shown}
    for _, row, detail in slate.flexes:
        cid = row["id"]
        if cid not in shown_ids:
            option = evaluated.get(cid)
            if option is None:
                option = rank_option(row, slate, project(cid))
            shown.append({**option, "optionalFlex": detail})
            break
    return options, shown


def worth_flex(row, shown):
    """Keep the optional flex card for a lane swap that dodges a revealed counter, or when its projected
    draft edge clearly beats every main card. Otherwise "play it in another lane" is noise."""
    if (row.get("flexPlan") or (0,))[0] == 2:
        return True
    edges = [other["draftDelta"] for other in shown if other is not row and other["draftDelta"] is not None]
    return row["draftDelta"] is not None and bool(edges) and row["draftDelta"] >= max(edges) + FLEX_EDGE


def trim_flex(shown):
    """Drop an optional flex card that has not earned its slot. Call once draft edges are known."""
    return [row for row in shown if not row.get("optionalFlex") or worth_flex(row, shown)]


def keep_focus(rows, size, focus):
    """Move the asked-about champion into the scored shortlist. Returns the new shortlist size."""
    index = next((i for i, row in enumerate(rows) if row["id"] == focus), None)
    if focus is None or index is None or index < size:
        return size
    rows.insert(size, rows.pop(index))
    return size + 1


def keep_builders(rows, size, pool, open_needs):
    """Make sure each open piece of the preferred composition has its best candidate from `pool` (in pool order)
    in the scored shortlist, even when the draft forecast would leave it out. Returns the new shortlist size."""
    for need in open_needs:
        if any(need in (row.get("preferenceNeeds") or ()) for row in rows[:size]):
            continue
        best = next((row for row in pool if need in (row.get("preferenceNeeds") or ())), None)
        if best is None:
            continue
        if best in rows:
            rows.remove(best)
        rows.insert(size, best)
        size += 1
    return size


def plan_cards(options, size=3):
    """With a preferred composition, the main cards always include the best pick that builds it and the
    engine's best pick without the preference; the rest follow the ranking. Cards keep the ranking order."""
    builders = [row for row in options if row.get("preferencePoints")]
    if not builders:
        return options[:size]
    unsteered = max(options, key=lambda row: (row["rankScore"] - row.get("preferencePoints", 0.),
                                              -options.index(row)))
    required = [builders[0]] + ([unsteered] if unsteered is not builders[0] else [])
    chosen = required + [row for row in options if row not in required][:size - len(required)]
    if not unsteered.get("preferencePoints"):
        unsteered["offPlanBest"] = True
    return sorted(chosen, key=options.index)


def with_ready_card(options, shown):
    """Give the last card to our best ready pick when it is close, so prepared picks are always on the table."""
    if len(shown) < 3 or any(row.get("readiness") == prep.READY for row in shown):
        return shown
    ready = next((row for row in options if row.get("readiness") == prep.READY and row["kind"] == "pick"), None)
    last = shown[-1]
    if (not ready or last.get("preferencePoints") or last.get("offPlanBest")
            or options[0]["rankScore"] - ready["rankScore"] > prep.CARD_GAP):
        return shown
    return [*shown[:-1], ready]


def score_options(state, catalog, home, enemy, current, matchup, scouting, policies, role_data=None,
                  *, shortlist_size=SHORTLIST_SIZE, focus=None):
    """Rank the next allied options. With `focus`, also return that champion's scored option."""
    state = prep.with_ready_comfort(state)
    config = state["config"]
    order = schedule(config["first"])
    start = len(state["actions"])
    next_index = next((i for i in range(start, len(order)) if order[i]["side"] == config["side"]),
                      None) if current else None
    next_us = order[next_index] if next_index is not None else None
    # One ordering cache per call: its keys pin the histories and comfort list they were ranked with.
    projection_cache = {}
    if current:
        baseline = projected_factors(state, catalog, home, enemy, matchup, projection_cache)
    else:
        baseline = scoring_factors(state, catalog, home, enemy, matchup), start == len(order), {}
    factors, full, _ = baseline
    score = {**score_balance(factors, matchup), "drivers": score_drivers(factors, matchup),
             "projected": bool(current), "fullProjection": full,
             "outlook": matchup.outlook(factors) if matchup else None}
    if not next_us:
        return (next_us, [], score, None) if focus is not None else (next_us, [], score)

    responses = (role_data or {}).get("responses") if config.get("responses") and config["source"] == "grid" else None
    if responses and config.get("hybrid") and "poolSide" not in responses:
        responses = {**responses, "poolSide": config["side"], "contextual": bool(config.get("contextual")),
                     "banImpact": bool(config.get("banImpact"))}
    prefix = state
    if responses:
        for i in range(start, next_index):
            guesses = []
            rotation_lines(opponent_view(prefix), catalog, enemy, home, role_data, [],
                           responses=responses, forecast=guesses)
            if not guesses:
                break
            prefix = {**prefix, "actions": [*prefix["actions"], {**order[i], "id": guesses[0]}]}
    prefix = complete_draft(prefix, catalog, home, enemy, until=next_index)
    if len(prefix["actions"]) != next_index:
        return (next_us, [], score, None) if focus is not None else (next_us, [], score)
    slate = recommendation_candidates(state, prefix, catalog, home, enemy, order, next_index, matchup,
                                      scouting, policies, role_data, trace=True, projection_cache=projection_cache,
                                      focus=focus)
    future = future_games(state)
    shortlist_size = keep_focus(slate.rows, shortlist_size, focus)
    plan = config.get("preferredComposition", "")
    plan_needs = ((preference.needs_by_weight(plan, team_picks(prefix, config["side"])) if next_us["kind"] == "pick"
                   else preference.threat_labels(plan)) if plan else [])
    shortlist_size = keep_builders(slate.rows, shortlist_size, slate.rows, plan_needs)

    # Options are projected from `prefix`, which holds the forecast opponent moves before our turn. Measure their
    # draft edge and Fearless effects against the same prefix, not the greedy line behind the board's score.
    option_baseline = baseline
    if current and len(prefix["actions"]) > start:
        option_baseline = projected_factors(prefix, catalog, home, enemy, matchup, projection_cache)

    def project(cid):
        return project_option(prefix, cid, catalog, home, enemy, matchup, option_baseline, future, projection_cache)

    if config.get("rotation") and (responses or not config.get("responses")):
        if responses and responses.get("contextual") and config.get("expanded"):
            roots_before = list(slate.rows)
            slate.rows = contextual_roots(slate.rows, shortlist_size, prefix, catalog, home, enemy,
                                          role_data, responses)
            shortlist_size = len(slate.rows)
            if focus is not None and not any(row["id"] == focus for row in slate.rows):
                slate.rows.extend(row for row in roots_before if row["id"] == focus)
                shortlist_size = len(slate.rows)
            shortlist_size = keep_builders(slate.rows, shortlist_size, roots_before, plan_needs)
        roots = slate.rows[:shortlist_size]
        allied_hybrid = bool(config.get("hybrid") and responses and responses["poolSide"] == config["side"])
        use_composition = allied_hybrid and config.get("executionRanking", False)
        use_packages = bool(config.get("rerank") and config.get("packages") and not config.get("banImpact"))
        coaching = bool(allied_hybrid and config.get("phaseWeights"))
        explore_packages = coaching and next_us["kind"] == "pick"
        lines = rotation_lines(prefix, catalog, home, enemy, role_data, [r["id"] for r in roots],
                               responses=responses, composition=use_composition, explore=True,
                               packages=use_packages or explore_packages, strategic=coaching, advisory=coaching)
        for row in roots:
            if line := lines.get(row["id"]):
                row["rotationPoints"] = line["points"]
                if config.get("rerank") and "contextRank" in row and not config.get("banImpact"):
                    weights = PHASE_WEIGHTS[next_us["phase"]] if config.get("phaseWeights") else UNIT
                    forecast = context_bonus(row["contextRank"])
                    demand = line.get("demand", 0.)
                    row["contextPoints"] = round(forecast * weights[0], 3)
                    row["phaseWeights"] = weights
                    if "package" in line and use_packages:
                        row["package"] = line["package"]
                    row["rotationPoints"] = adjustment(forecast, demand, round(line["points"]-demand, 3),
                                                        weights, row.get("package", {}).get("points", 0.))
                    if coaching:
                        attach_evidence(row, line, config.get("strategyMode", ""))
                    if "packageMoves" in line and use_packages:
                        original = line["moves"]
                        line["moves"] = line["packageMoves"]
                        line["alternatives"] = [original] + [moves for moves in line["alternatives"]
                                                             if moves != line["moves"]]
                if "banScenario" in line:
                    row["banScenario"] = line["banScenario"]
                row["rotationMoves"] = line["moves"]
                row["rotationAlternatives"] = line["alternatives"]
                if allied_hybrid:
                    row["compositionPoints"] = line.get("compositionPoints", 0.)
                    actions = [*prefix["actions"], {**next_us, "id": row["id"]}, *line["moves"]]
                    simulated = {"actions": actions}
                    row["executionRead"] = projected_read(team_picks(simulated, config["side"]),
                                                          team_picks(simulated, other(config["side"])))
                if "demand" in line:
                    row["demandPoints"] = round(line["demand"] * row.get("phaseWeights", UNIT)[1], 3)
                    target = config["team" if row["kind"] == "pick" else "opponent"].casefold()
                    use_pools = config.get("playerPools", True) and responses.get("poolSide") in (None, config["side"])
                    profiles = responses["pools"].get(target, []) if use_pools else []
                    row["responseEvidence"] = {
                        "usePools": use_pools,
                        "slotCount": responses["slots"][next_index].get(row["id"], 0),
                        "slotGames": sum(responses["slots"][next_index].values()),
                        "poolGames": max((p.get(row["id"], 0) for p in profiles), default=None)}
                row["rotationText"] = ("Provisional · " if next_index > start and line["moves"] else "") + " → ".join(
                    f"{move['side'].title()} {move['kind']} {catalog.name(move['id'])}"
                    for move in line["moves"])
    if projections_affect_rank(slate.policy, future[1]):
        options, shown = rank_recommendations(slate, catalog, project, shortlist_size=shortlist_size)
    else:
        # All candidates use the same number of legal slots. With neither
        # projection term weighted, only the displayed cards need previews.
        options, shown = rank_recommendations(slate, catalog, lambda _: (None, None, [], []),
                                              shortlist_size=shortlist_size)
        shown = [rank_option(row, slate, project(row["id"])) for row in shown]
    shown = trim_flex(shown)
    focused = None
    if focus is not None:
        position = next((i for i, row in enumerate(options) if row["id"] == focus), None)
        if position is not None:
            option = next((row for row in shown if row["id"] == focus and not row.get("optionalFlex")), None)
            if option is None:
                option = options[position]
                if option["draftDelta"] is None:
                    option = rank_option(slate.rows[next(i for i, row in enumerate(slate.rows) if row["id"] == focus)],
                                         slate, project(focus))
            focused = {"option": option, "rank": position + 1, "considered": len(options)}
    for row in shown if focused is None or focused["option"] in shown else [*shown, focused["option"]]:
        row["projectedBefore"] = prefix["actions"][start:]
        row["cardReasons"] = recommendation_reasons(row, scouting, home, enemy, config)
        row["tagline"] = recommendation_tagline(row, scouting, home, enemy, config, catalog)
        row["summary"] = " ".join(entry["text"] for entry in row["cardReasons"])
    if focus is not None:
        return next_us, shown, score, focused
    return next_us, shown, score


def prepared_roles(role_data, scouting_data, config, side, home, enemy):
    """Copy the role scouting for one analysis, with lane data and the response model set for this series."""
    role_data = ({**(role_data or {}), "lane": (scouting_data or {}).get("lane", {})}
                 if role_data is not None and config["source"] == "grid" else {} if role_data is not None else None)
    if role_data and role_data.get("responses"):
        if not config.get("responses") or not (home["games"] or enemy["games"]):
            role_data.pop("responses")
        elif config.get("hybrid"):
            # Pin this to map side before mirroring the state for opponent cards and forecasts.
            role_data["responses"] = {**role_data["responses"], "poolSide": side,
                                      "contextual": bool(config.get("contextual")),
                                      "banImpact": bool(config.get("banImpact"))}
    return role_data


def analyze(state, catalog, db_path, model=None, scouting_data=None, policies=None, role_data=None,
            *, executor=None, macro_scouting=None):
    config = state["config"]
    side = config["side"]
    current = next_move(state)
    macro_ready = len(state["actions"]) == len(ACTIONS) or finished(state)
    if not current and not state["actions"] and state["games"]:
        final = state["games"][-1]
        state = {**state, "actions": final["actions"],
                 "config": {**config, "side": final["side"], "first": final["first"]}}
        side = final["side"]
    choices = legal_choices(state, catalog)
    home, enemy = analytics_history(state, catalog, db_path)
    ours = team_picks(state, side)
    their_side = other(side)
    theirs = team_picks(state, their_side)
    role_data = prepared_roles(role_data, scouting_data, config, side, home, enemy)
    ally_roles = RolePlans(catalog, role_data or {}, config["team"], config.get("patch", ""))
    enemy_roles = RolePlans(catalog, role_data or {}, config["opponent"], config.get("patch", ""))
    lanes = {side: ally_roles.tags(ours), their_side: enemy_roles.tags(theirs)}
    for tags in lanes.values():
        for cid, tag in tags.items():
            if tag["role"]:
                tag["lowSupport"] = low_support_detail(role_data or {}, cid, tag["role"], catalog.name(cid))
    open_roles = (set(ally_roles.plans(ours)[0].values()) if ally_roles.plans(ours)
                  else coverage(ours, catalog))
    matchup = grid_matchup(model, state["config"])
    scouting = Scouting(scouting_data, config, catalog) if scouting_data and config["source"] == "grid" else None
    opponent_args = None
    opponent_future = None
    upcoming = {}
    if current:
        for turn in schedule(config["first"])[len(state["actions"]):]:
            upcoming.setdefault(turn["side"], turn["kind"])
    if their_side in upcoming:
        opponent = opponent_view(state)
        opponent_config = opponent["config"]
        opponent_matchup = grid_matchup(model, opponent_config)
        opponent_scouting = Scouting(scouting_data, opponent_config, catalog) if scouting else None
        opponent_args = (opponent, catalog, enemy, home, current, opponent_matchup,
                         opponent_scouting, policies, role_data)
        if executor is not None and side in upcoming:
            expected = future_games(state)[1]
            our_policy = tuned_policy(upcoming[side], matchup, scouting, policies) or LEGACY
            their_policy = tuned_policy(upcoming[their_side], opponent_matchup, opponent_scouting, policies) or LEGACY
            # Fast previews cost less than copying the scouting snapshot to the worker.
            if projections_affect_rank(our_policy, expected) and projections_affect_rank(their_policy, expected):
                try:
                    opponent_future = executor.submit(score_options, *opponent_args)
                except (BrokenProcessPool, OSError, RuntimeError):
                    pass
    next_us, options, score = score_options(state, catalog, home, enemy, current, matchup, scouting, policies, role_data)
    lineup = set(ours)
    composition = [{"label": label, "covered": bool(lineup & pool)}
                   for label, pool in COMPOSITION_TRAITS.items()]
    forecast = []
    if current and current["side"] != side:
        counts = enemy["picks" if current["kind"] == "pick" else "bans"]
        total = enemy["games" if current["kind"] == "pick" else "ban_games"]
        forecast = [{"id": row["id"], "count": counts[row["id"]], "games": total}
                    for row in sorted(choices, key=lambda c: (-counts[c["id"]], c["name"]))
                    if counts[row["id"]] > 0][:3]
        if (role_data or {}).get("responses"):
            guesses = []
            rotation_lines(opponent, catalog, enemy, home, role_data, [],
                           responses=role_data["responses"], forecast=guesses)
            forecast = [{"id": cid, "count": counts[cid], "games": total, "model": True} for cid in guesses]
    opponent_result = None
    if opponent_future is not None:
        try:
            opponent_result = opponent_future.result()
        except Exception:  # noqa: BLE001 - any worker failure falls back to scoring in this process
            opponent_result = None
    if opponent_result is None and opponent_args is not None:
        opponent_result = score_options(*opponent_args)
    next_opponent, opponent_options, _ = opponent_result or (None, [], None)
    macro = None
    if macro_ready and len(ours) == len(theirs) == len(ROLES):
        archive = macro_scouting if config["source"] == "grid" else None
        our_plan = next(iter(ally_roles.plans(ours)), {})
        their_plan = next(iter(enemy_roles.plans(theirs)), {})
        alone = {tag["role"]: tag["lowSupport"] for tag in lanes[side].values() if tag.get("lowSupport")}
        macro = analyze_macro(archive, ours, theirs, our_plan, their_plan, catalog, config["source"],
                              (config["team"], config["opponent"]), side, alone)
    previews(state, next_us, options, catalog, home, enemy, role_data, enemy_roles)
    prediction = predictions(opponent, next_opponent, opponent_options, forecast, catalog, home, enemy,
                             role_data) if next_opponent else None
    return {"livePlans": live_plans(ours, theirs, ally_roles, enemy_roles, catalog, score_strengths(score)),
            "prediction": prediction,
            "nextUs": next_us, "recommendations": options, "forecast": forecast,
            "responseModel": bool((role_data or {}).get("responses")),
            "nextOpponent": next_opponent, "opponentRecommendations": opponent_options, "draftScore": score,
            "lanes": lanes, "compPlans": {side: composition_profile(ours), their_side: composition_profile(theirs)},
            "macroStrategy": macro,
            "preference": preference.status(config.get("preferredComposition", ""), ours),
            "composition": composition, "gaps": [row["label"] for row in composition if not row["covered"]],
            "openRoles": [role for role in ROLES if role not in open_roles],
            "sample": {"ourGames": home["games"], "opponentGames": enemy["games"],
                       "opponentBanGames": enemy["ban_games"], "opponentSide": enemy["side"],
                       "source": config["source"], "outcomeGames": scouting_data["games"] if scouting else 0,
                       "laneGames": scouting_data["lane_games"] if scouting else 0}}


def report(state, analysis, catalog):
    if choice_turn(state):
        return "Complete Right of Choice to see the next pick and ban recommendations."
    next_us = analysis["nextUs"]
    recs = analysis["recommendations"]
    if not next_us:
        if macro := analysis.get("macroStrategy"):
            # Lead with measured GRID evidence; the composition read is a kit rule of thumb.
            evidence = (macro.get("patterns") or {}).get("headline")
            first = f"{evidence}." if evidence else macro["composition"]["plan"]
            return f"Draft complete. {first} Open Game plan for matchup notes and record the winner after the game."
        return "Draft complete. Review the lineups and record the winner to advance the series."
    if not recs:
        return f"No grounded {next_us['kind']} suggestions for this position. Review the available pool."
    best = recs[0]
    prefix = f"Next for us · {next_us['kind'].title()} **{catalog.name(best['id'])}**."
    alternatives = ", ".join(catalog.name(row["id"]) for row in recs[1:])
    lines = [prefix, best["summary"]]
    lines.append("Open Why? on any option for its full score and evidence.")
    if alternatives:
        lines.append(f"Alternatives: {alternatives}.")
    if analysis["forecast"]:
        rival = analysis["forecast"][0]
        if rival["count"]:
            lines.append(f"Opponent watch: {catalog.name(rival['id'])} appeared in {rival['count']}/{rival['games']} sampled drafts for their current action.")
        else:
            # The response model can forecast a champion this team has not drafted in the sample.
            lines.append(f"Opponent watch: {catalog.name(rival['id'])} is the forecast's top read for their current action,"
                         f" though it does not appear in their {rival['games']} sampled drafts.")
    sample = analysis["sample"]
    if not sample["opponentGames"]:
        lines.append("No imported scouting games for this opponent. GRID-wide records may still apply.")
    elif sample["opponentGames"] < 8:
        lines.append("Small opponent sample. Treat its frequencies as weak evidence.")
    return " ".join(lines)


def is_explanation_question(text):
    words = text.casefold().split()
    return any(word.strip("?!.,") in ("why", "reason", "reasons", "reasoning", "evidence") for word in words)


def local_answer(text, state, analysis, catalog):
    lower = text.casefold()
    if is_explanation_question(text) and analysis["recommendations"]:
        options = analysis["recommendations"]
        row = next((row for row in options if catalog.name(row["id"]).casefold() in lower), options[0])
        record = next(entry["text"] for entry in row["cardReasons"] if entry["label"] == "Win rate")
        reasons = [f"{entry['label']}. {entry['detail']}"
                   for entry in row["scoutingReasons"] + row["fearlessReasons"]
                   if entry["points"] and entry.get("category") != CATEGORIES[0]]
        rule = [entry["detail"] for entry in row["fearlessReasons"] if entry["label"] == "Fearless rule"]
        draft = (f"Draft score {row['draftDelta']:+.1f}." if row["draftDelta"] is not None
                 else "Draft projection unavailable.")
        return " ".join([f"**{catalog.name(row['id'])}**. {draft} Ranking {row['rankScore']:+.2f}.",
                         record, *row["reasons"], *reasons[:3], *rule,
                         "Open Why? on the option to see the full breakdown."])
    if "score" in lower or "draft edge" in lower:
        score = analysis["draftScore"]
        phase = "Projected draft score" if score["projected"] else "Final draft score"
        drivers = ", ".join(f"{row['label']} {row['points']:+.1f} for us" for row in score["drivers"])
        reason = f" Main factors: {drivers}." if drivers else ""
        outlook = score["outlook"]
        if outlook:
            reason += f" Your win outlook is {outlook['strength']:.1f}% before draft"
            if score["fullProjection"]:
                reason += f" and {outlook['adjusted']:.1f}% with the draft."
                if not outlook["draftValidated"]:
                    reason += " The backtest did not establish a reliable gain from draft."
            else:
                reason += "."
        return (f"{phase}: {score['ours']:.1f} for us, {score['opponent']:.1f} for them."
                f"{reason} {report(state, analysis, catalog)}")
    if "fearless" in lower or "locked" in lower or "unavailable" in lower:
        active = blocked(state, catalog)
        fearless = [catalog.name(cid) for cid, reason in active.items() if reason.startswith("Fearless")]
        summary = ", ".join(fearless) if fearless else "None yet"
        return f"Fearless carryover: {summary}. Picks by either team in completed games carry forward. Ordinary bans expire after each game. {report(state, analysis, catalog)}"
    if "comp" in lower or "role" in lower or "engage" in lower:
        gaps = ", ".join(analysis["gaps"]) or "none identified by the heuristics"
        roles = ", ".join(analysis["openRoles"]) or "none"
        return f"Open roles: {roles}. Composition needs: {gaps}. {report(state, analysis, catalog)}"
    return report(state, analysis, catalog)
