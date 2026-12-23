"""The engine's opinion on one pick or ban that the coach is considering."""

from draft_room.analysis.coach import prepared_roles, score_options, team_picks
from draft_room.analysis import preference
from draft_room.analysis.coaching import opponent_view
from draft_room.analysis.draft_strategy import RolePlans
from draft_room.analysis.match_model import grid_matchup
from draft_room.analysis.recommend_evidence import CATEGORIES, Scouting, win_rate
from draft_room.domain.champions import CARRY, ENGAGE, FRONTLINE, MAGIC, ROLES
from draft_room.domain.state import blocked, next_move, other
from draft_room.grid.history import analytics_history
from draft_room.grid.scouting import LANING_ROLES, ordered_pair

TOOLS = (("engage", ENGAGE), ("frontline", FRONTLINE), ("magic damage", MAGIC), ("sustained damage", CARRY))
# Lane gold near 15 minutes, after shrinking small samples toward even.
LANE_DANGER, LANE_EDGE = -250, 250
LANE_SHRINK, LANE_MINIMUM = 12, 5
# Head-to-head game results against a revealed champion, in any role.
VERSUS_MINIMUM = 8
# Gap in recommendation points to the engine's best other option. Across replayed turns the
# shown top three sit within about 1.0 point of each other; most legal options trail by 1.5 or more.
CLOSE_GAP, WIDE_GAP = .35, 1.0
# Options ranked this high stay playable even when the gap is wide.
SHOWN, PLAYABLE_RANK = 3, 8
RISK_LABELS = {"Lane risk", "Blind-pick risk", "Trade-off", "Unresolved roles"}
# Sort key that puts a lane swap or a flex card's plan ahead of every scored reason.
LEAD = 10.
# Recommendation points a win record must add or cost before it reads as a reason rather than a footnote.
WIN_MINIMUM = .05
# A player needs this many recent appearances before an empty pool counts against a pick.
POOL_MINIMUM = 10


def lane_matchups(cid, role, theirs, their_lanes, scouting, catalog):
    """Laning and head-to-head evidence against each revealed opposing champion."""
    rows = []
    if not scouting:
        return rows
    for rival in theirs:
        name = catalog.name(rival)
        key = ordered_pair(cid, rival)
        rival_role = (their_lanes.get(rival) or {}).get("role")
        direct = bool(role) and rival_role == role
        entry = {"id": rival, "role": rival_role, "direct": direct, "tone": "neutral", "points": 0.0}
        notes = []
        if direct and role in LANING_ROLES:
            gold, games = scouting.data["lane"].get(f"{role}|{key}", (0, 0))
            if games:
                average = (gold if cid < rival else -gold) / games
                shrunk = average * games / (games + LANE_SHRINK)
                entry["laneGold"] = {"average": round(average), "games": games}
                if games >= LANE_MINIMUM and shrunk <= LANE_DANGER:
                    entry["tone"], entry["points"], entry["basis"] = "risk", shrunk, "lane"
                elif games >= LANE_MINIMUM and shrunk >= LANE_EDGE:
                    entry["tone"], entry["points"], entry["basis"] = "edge", shrunk, "lane"
                notes.append(f"{average:+,.0f} gold at 15 min in {games} {role} games"
                             + (" (small sample)" if games < LANE_MINIMUM else ""))
        wins, games = scouting.data["versus"].get(key, (0, 0))
        if games:
            record = (wins if cid < rival else games - wins, games)
            entry["versus"] = {"wins": record[0], "games": games}
            rate = win_rate(record)
            if games >= VERSUS_MINIMUM and entry["tone"] == "neutral":
                if rate <= .4:
                    entry["tone"], entry["points"] = "risk", -100 * (.5 - rate)
                elif rate >= .6:
                    entry["tone"], entry["points"] = "edge", 100 * (rate - .5)
            notes.append(f"{catalog.name(cid)} won {record[0]} of {games} games against it")
        if not notes:
            continue
        where = f"{rival_role} lane opponent" if direct else "revealed pick"
        entry["text"] = f"Into {name} ({where}): " + "; ".join(notes) + "."
        rows.append(entry)
    rows.sort(key=lambda row: (not row["direct"], -abs(row["points"])))
    return rows


def games_text(count):
    return f"{count} recent game{'' if count == 1 else 's'}"


def player_fit(cid, role, pools):
    """The acting team's player in this role, and how often they played the champion."""
    if not role or not pools:
        return None
    player = next((row for row in pools if row.get("role") == role), None)
    if player is None:
        return None
    games = player.get("counts", {}).get(cid, 0)
    wins, played = (player.get("records") or {}).get(cid, (0, 0))
    return {"name": player.get("name") or role, "role": role, "games": games,
            "record": [wins, played] if played else None,
            "appearances": sum(player.get("counts", {}).values())}


def tools_added(cid, ours):
    lineup = set(ours)
    return [label for label, pool in TOOLS if cid in pool and not lineup & pool]


def tools_missing(ours, cid):
    # Damage profiles are too coarse to call a gap here; engage, frontline and magic damage are clear.
    lineup = {*ours, cid}
    return [label for label, pool in TOOLS[:3] if not lineup & pool]


def evaluate_choice(state, cid, catalog, db_path, model=None, scouting_data=None, policies=None, role_data=None,
                    pools=None):
    """Score one champion for the open turn, from the acting team's side."""
    current = next_move(state)
    if not current:
        raise ValueError("There is no open pick or ban in this draft.")
    if cid not in catalog.by_id:
        raise ValueError("Choose a champion from the pool.")
    reason = blocked(state, catalog).get(cid)
    if reason:
        raise ValueError(f"{catalog.name(cid)} is unavailable · {reason}.")
    config = state["config"]
    home, enemy = analytics_history(state, catalog, db_path)
    roles = prepared_roles(role_data, scouting_data, config, config["side"], home, enemy)
    ours_side = current["side"] == config["side"]
    acting = state if ours_side else opponent_view(state)
    acting_home, acting_enemy = (home, enemy) if ours_side else (enemy, home)
    settings = acting["config"]
    side = settings["side"]
    matchup = grid_matchup(model, settings)
    scouting = Scouting(scouting_data, settings, catalog) if scouting_data and settings["source"] == "grid" else None
    _, shown, score, focused = score_options(acting, catalog, acting_home, acting_enemy, current, matchup, scouting,
                                             policies, roles, focus=cid)
    ours, theirs = team_picks(acting, side), team_picks(acting, other(side))
    patch = settings.get("patch", "")
    ally = RolePlans(catalog, roles or {}, settings["team"], patch)
    rival = RolePlans(catalog, roles or {}, settings["opponent"], patch)
    return build_opinion(cid, current, focused, shown, score, ours, theirs, ally, rival, scouting, catalog, settings,
                         acting_home, acting_enemy, pools or {})


def recommendation_reads(state, analysis, catalog, db_path, scouting_data=None, role_data=None, pools=None):
    """Attach the engine read to each recommended option, for the turn and projected moves it was ranked on."""
    lists = (("recommendations", "nextUs", False), ("opponentRecommendations", "nextOpponent", True))
    if not any(analysis.get(key) and analysis.get(turn) for key, turn, _ in lists):
        return
    config = state["config"]
    home, enemy = analytics_history(state, catalog, db_path)
    roles = prepared_roles(role_data, scouting_data, config, config["side"], home, enemy) or {}
    pools = pools or {}
    for key, turn_key, mirrored in lists:
        rows, turn = analysis.get(key) or [], analysis.get(turn_key)
        if not rows or not turn:
            continue
        acting = opponent_view(state) if mirrored else state
        acting_home, acting_enemy = (enemy, home) if mirrored else (home, enemy)
        acting_pools = {"team": pools.get("opponent"), "opponent": pools.get("team")} if mirrored else pools
        settings = acting["config"]
        side = settings["side"]
        scouting = Scouting(scouting_data, settings, catalog) if scouting_data and settings["source"] == "grid" else None
        patch = settings.get("patch", "")
        ally = RolePlans(catalog, roles, settings["team"], patch)
        rival = RolePlans(catalog, roles, settings["opponent"], patch)
        ranked = [row for row in rows if not row.get("optionalFlex")]
        for row in rows:
            # Read the option against the moves the engine assumed before this turn.
            prefix = {"actions": [*acting["actions"], *row.get("projectedBefore", [])]}
            rank = ranked.index(row) + 1 if row in ranked else len(ranked) + 1
            read = build_opinion(row["id"], turn, {"option": row, "rank": rank, "considered": None}, rows, None,
                                 team_picks(prefix, side), team_picks(prefix, other(side)), ally, rival, scouting,
                                 catalog, settings, acting_home, acting_enemy, acting_pools)
            read.pop("alternatives")
            row["read"] = read


# Card labels that come from the shortlist score, and the shortlist entry behind each.
SHORTLIST_LABELS = {"Team familiarity": "Our pick priority", "Opponent priority": "Opponent pick priority",
                    "Comfort pick": "Our comfort", "Engage denial": "Engage denial", "Known pairing": "Known pairing",
                    "Composition": "Composition fit"}


def reason_points(option):
    """Recommendation points behind each card line, keyed by its text (or label for shortlist lines)."""
    points = {}
    weights = option.get("finalWeights") or {}
    for key, weight in (("duoReasons", weights.get("duo", 1)), ("strategyReasons", weights.get("strategy", 1)),
                        ("stageReasons", weights.get("stage", 1)), ("scoutingReasons", 1)):
        for entry in option.get(key) or []:
            if entry.get("summary"):
                points[entry["summary"]] = round(entry["points"] * (weight if key != "scoutingReasons" else 1), 3)
    scale = option.get("shortlistScale") or 24
    fit = weights.get("fit", 1)
    shortlist = {}
    for entry in option.get("shortlistReasons") or []:
        shortlist[entry["label"]] = shortlist.get(entry["label"], 0) + entry["points"] / scale * fit
    for label, source in SHORTLIST_LABELS.items():
        if source in shortlist:
            points[label] = round(shortlist[source], 3)
    return points


def likely_role(plans, cid):
    return plans[0][cid] if plans else None


def build_opinion(cid, turn, focused, shown, score, ours, theirs, ally, rival, scouting, catalog, settings,
                  home, enemy, pools):
    kind = turn["kind"]
    name = catalog.name(cid)
    option = (focused or {}).get("option")
    others = [row for row in shown if row["id"] != cid]
    best = next((row for row in others if not row.get("optionalFlex")), None)
    rank = (focused or {}).get("rank")
    considered = (focused or {}).get("considered")
    gap = round(best["rankScore"] - option["rankScore"], 3) if option and best else 0.0
    their_lanes = rival.tags(theirs)
    strengths, risks = [], []
    swap_risk = None

    def add(rows, label, text, weight=1, points=0.0):
        if text and not any(row["text"] == text for row in rows):
            rows.append({"label": label, "text": text, "weight": weight, "points": round(points, 3)})

    if option:
        # What each card line adds to the rank, so reasons read in order of weight and a line that
        # costs points is listed as a trade-off.
        contribution = reason_points(option)
        # A Fearless gain or cost line counts only when the Fearless term is weighted at all.
        fearless = option.get("fearlessPoints") or 0
        signs = {"Readiness": option.get("readinessPoints") or 0, "Fearless gain": abs(fearless), "Fearless cost": -abs(fearless),
                 "Later pick effect": option.get("laterRankPoints") or 0}
        for entry in option.get("cardReasons", []):
            if entry["label"] == "Win rate" or (entry["label"] in signs and not signs[entry["label"]]):
                continue
            points = signs.get(entry["label"], contribution.get(entry["text"], contribution.get(entry["label"], 0.0)))
            if entry["label"] in signs and signs[entry["label"]] < 0:
                add(risks, entry["label"], entry["text"])
            elif entry["label"] in RISK_LABELS:
                add(risks, entry["label"], entry["text"], 2 if entry["label"] == "Lane risk" else 1)
            elif entry.get("context") or entry["label"] in ("Possible line", "Projected plan"):
                continue
            elif points < 0:
                add(risks, entry["label"], entry["text"])
            else:
                add(strengths, entry["label"], entry["text"], points=points)
        # Win rate: the champion's record for the picking team (ours for a pick, theirs for a ban). When the
        # ranking weighs it, it is a reason or a trade-off like any other; otherwise it stays a footnote.
        win = next((entry for entry in option.get("cardReasons", []) if entry["label"] == "Win rate"), None)
        win_points = round(sum(entry["points"] for entry in option.get("scoutingReasons") or []
                               if entry.get("category") == CATEGORIES[0])
                           + sum(entry["points"] for entry in option.get("stageReasons") or []
                                 if "win record" in entry["label"]), 3)
        if win and not win["context"] and win_points >= WIN_MINIMUM:
            add(strengths, "Win rate", win["text"], points=win_points)
        elif win and not win["context"] and win_points <= -WIN_MINIMUM:
            add(risks, "Win rate", win["text"])
        # A lane swap that dodges a revealed counter is the reason to look at a flex at all, so it leads the
        # list even though the ranking gives it no points; a plain flex card leads with its plan.
        dodge = next((entry for entry in option.get("strategyReasons") or []
                      if entry["label"] == "Flex away from counter"), None)
        lane = option.get("primaryLane")
        if dodge and (option.get("optionalFlex") or not lane or lane == dodge.get("role")):
            add(strengths, "Lane swap", dodge["summary"], points=LEAD)
            # The swap may use a lane pros play but this team has not; that is its cost.
            add(risks, "Untested swap", dodge.get("unplayed"))
        elif dodge:
            # The card plays the champion in its usual lane; the swap is another plan for the same pick, and
            # its risk is added after the verdict, which is about the usual lane.
            add(strengths, "Swap option", dodge["summary"], points=contribution.get(dodge["summary"], 0.0))
            swap_risk = dodge.get("unplayed")
        elif option.get("optionalFlex"):
            add(strengths, "Flex plan", option["optionalFlex"], points=LEAD)
        verb = "pick" if kind == "pick" else "ban"
        # The draft-history forecast and slot demand are usually the largest ranking terms. One line
        # carries both, so champion-specific reasons still fit on the card.
        forecast = option.get("contextPoints") or 0
        demand = option.get("demandPoints") or 0
        evidence = option.get("responseEvidence") or {}
        slot = (f"{'Banned' if kind == 'ban' else 'Picked'} at this slot in {evidence['slotCount']}/"
                f"{evidence['slotGames']} recent drafts." if evidence.get("slotGames") else "")
        # A forecast past fifth place still adds a little, but is not a reason a coach would act on.
        if option.get("contextRank") and option["contextRank"] <= 5 and forecast > 0:
            place = {1: f"the most likely {verb}", 2: f"the second most likely {verb}",
                     3: f"the third most likely {verb}"}.get(option["contextRank"], f"one of the five most likely {verb}s")
            # The forecast blends league drafts with the teams' own recent drafts (see analysis.responses).
            sources = (f"{settings['team']}'s own drafts" if kind == "pick"
                       else f"{settings['team']}'s bans and {settings['opponent']}'s picks")
            add(strengths, "Draft forecast", f"{place[0].upper() + place[1:]} at this point, from recent pro drafts "
                f"and {sources}. " + (slot if demand > 0 else ""), points=forecast + max(demand, 0))
        elif slot and demand >= .15:
            add(strengths, "Draft forecast", slot, points=demand)
        if slot and demand <= -.15:
            add(risks, "Rare at this slot", slot)
        exposed = [entry for entry in option.get("laterPickReasons", [])
                   if entry.get("champion") and entry.get("rawPoints", entry["points"]) < 0]
        if exposed:
            add(risks, "Can be countered",
                "Likely answers still open · " + ", ".join(entry["summary"] for entry in exposed[:2]) + ".")

    role = None
    matchups = []
    fit = None
    if kind == "ban" and (plan := settings.get("preferredComposition", "")):
        # A ban that removes a champion able to break the coach's preferred composition.
        pieces = option["preferenceNeeds"] if option and "preferenceNeeds" in option else preference.threats(plan, cid)
        add(strengths, "Preferred plan", preference.protects(plan, pieces) if pieces else "",
            points=(option or {}).get("preferencePoints", preference.threat_points(pieces)))
    if kind == "pick":
        # The coach's preferred composition for this game: what this pick adds to it, or what skipping it costs.
        if plan := settings.get("preferredComposition", ""):
            pieces = (option["preferenceNeeds"] if option and "preferenceNeeds" in option
                      else preference.filled(plan, ours, cid))
            add(strengths, "Preferred plan", preference.describe(plan, pieces) if pieces else "",
                points=(option or {}).get("preferencePoints", preference.points(plan, pieces)))
            add(risks, "Off plan", preference.off_plan(plan, ours, cid))
        plans = ally.plans((*ours, cid))
        # A flex card or a lane swap plays the champion in the plan's lane, not its usual one.
        flex_lane = (option or {}).get("flexRole") if (option or {}).get("optionalFlex") else None
        dodge_lane = next((entry.get("role") for entry in (option or {}).get("strategyReasons") or []
                           if entry["label"] == "Flex away from counter"), None)
        role = flex_lane or (option or {}).get("primaryLane") or dodge_lane or likely_role(plans, cid)
        if not plans:
            add(risks, "Role overlap", f"{name} does not fit the open lanes next to the current picks.", 3)
        matchups = lane_matchups(cid, role, theirs, their_lanes, scouting, catalog)
        if any(row["direct"] and row["tone"] == "risk" for row in matchups):
            # The lane row below states the same gold deficit with the head-to-head record.
            risks[:] = [row for row in risks if row["label"] != "Lane risk"]
        # Results against champions in other lanes stay in the matchup list; only the lane opponent is a call.
        for row in matchups:
            # Lane gold makes it a lane call; game results alone say how the matchup went overall.
            lane = row.get("basis") == "lane"
            if row["direct"] and row["tone"] == "risk":
                add(risks, "Lane danger" if lane else "Poor matchup", row["text"], 2)
            elif row["direct"] and row["tone"] == "edge":
                add(strengths, "Lane edge" if lane else "Good matchup", row["text"])
        added = tools_added(cid, ours)
        if added and not any(row["label"] == "Composition" for row in strengths):
            add(strengths, "Composition", "Adds " + " and ".join(added) + " to the lineup.")
        missing = tools_missing(ours, cid)
        if missing and len(ours) >= 3:
            add(risks, "Composition gap", "Still missing " + " and ".join(missing) + " after this pick.")
        fit = player_fit(cid, role, pools.get("team"))
        if fit and fit["games"]:
            add(strengths, "Player pool", f"{fit['name'].strip()} ({role}) played it in {games_text(fit['games'])}.")
        elif fit and fit["appearances"] >= POOL_MINIMUM:
            add(risks, "Player pool", f"{fit['name']} ({role}) has no recorded games on {name} "
                f"in {fit['appearances']} recent appearances.", 2)
    else:
        plans = rival.plans((*theirs, cid))
        role = likely_role(plans, cid)
        picks, games = enemy["picks"].get(cid, 0), enemy["games"]
        if picks:
            if not any(row["label"] == "Opponent priority" for row in strengths):
                add(strengths, "Opponent priority",
                    f"{settings['opponent']} picked it in {picks}/{games} recent games.")
        elif games:
            add(risks, "Low priority", f"{settings['opponent']} did not pick it in {games} recent games.")
        if theirs and not plans:
            add(risks, "Role filled", f"{settings['opponent']} already covers the lanes {name} usually plays.")
        fit = player_fit(cid, role, pools.get("opponent"))
        if fit and fit["games"]:
            add(strengths, "Player pool", f"Their {role} {fit['name'].strip()} played it in {games_text(fit['games'])}.")
        ours_count, our_games = home["picks"].get(cid, 0), home["games"]
        if our_games and ours_count / our_games >= .12:
            add(risks, "Own priority", f"{settings['team']} also picked it in {ours_count}/{our_games} games. "
                "A ban takes it from both teams.")

    verdict = judge(kind, rank, gap, option, risks, settings["team"])
    add(risks, "Untested swap", swap_risk)
    if verdict["level"] == "flex" and any(row["label"] == "Lane swap" for row in strengths):
        verdict = {**verdict, "label": "Lane swap", "text": "Swaps lanes to dodge a revealed counter."}
    alternatives = [{"id": row["id"], "tagline": row.get("tagline", ""), "draftDelta": row.get("draftDelta"),
                     "flex": bool(row.get("optionalFlex"))} for row in others][:3]
    listed = {row["text"] for row in (*strengths, *risks)}
    record = next((entry["text"] for entry in (option or {}).get("cardReasons", [])
                   if entry["label"] == "Win rate" and entry["text"] not in listed), "")
    # The draft forecast often adds the most points, but it says what teams usually do rather than why this
    # champion fits, so it is reported as popularity and never as a reason.
    popularity = next((row["text"].strip() for row in strengths if row["label"] == "Draft forecast"), "")
    strengths = sorted((row for row in strengths if row["label"] != "Draft forecast"), key=lambda row: -row["points"])[:5]
    risks.sort(key=lambda row: -row["weight"])
    return {"id": cid, "kind": kind, "side": turn["side"], "phase": turn["phase"], "team": settings["team"],
            "opponent": settings["opponent"], "role": role, "verdict": verdict,
            "note": ((settings.get("notes") or {}).get("champions") or {}).get(cid, ""),
            "strengths": strengths, "popularity": popularity, "risks": risks[:5], "matchups": matchups, "player": fit,
            "record": record, "rank": rank, "considered": considered, "gap": gap,
            "draftDelta": (option or {}).get("draftDelta"), "bestDelta": (best or {}).get("draftDelta"),
            "best": best["id"] if best else None, "tagline": (option or {}).get("tagline", ""),
            "alternatives": alternatives, "outlook": score.get("ours") if score else None}


def judge(kind, rank, gap, option, risks, team="our team"):
    """One verdict from the engine's ranking, softened or hardened by the concrete risks."""
    severe = sum(row["weight"] >= 2 for row in risks)
    if option is None:
        return {"level": "unknown", "label": "No engine read",
                "text": "The engine could not score this option at this turn."}
    if any(row["weight"] >= 3 for row in risks):
        return {"level": "avoid", "label": "Not advised", "text": risks[0]["text"]}
    if option.get("optionalFlex"):
        return {"level": "flex", "label": "Flex option",
                "text": f"Keeps {team}'s lane assignments open. The lane plan is advisory."}
    higher = max(0, (rank or 1) - 1)
    if rank == 1:
        level, label, text = "top", "Engine's choice", f"The engine's top {kind} for this turn."
    elif rank <= SHOWN or gap <= CLOSE_GAP:
        level, label, text = "good", f"Good {kind}", "Close to the engine's best option."
    elif rank <= PLAYABLE_RANK or gap <= WIDE_GAP:
        level, label = "playable", "Playable"
        text = f"Reasonable. The engine rates {higher} option{'s' * (higher != 1)} higher."
    else:
        level, label = "weak", "Low engine rating"
        text = "The engine rates many options higher. Take it only for a plan the model does not see."
    if severe and level in ("top", "good"):
        level, label, text = "tradeoff", "Good, with trade-offs", "Strong option, but weigh the risks below."
    elif severe >= 2 and level in ("playable", "weak"):
        level, label, text = "risky", "Risky", "Several clear risks and a lower engine rating."
    return {"level": level, "label": label, "text": text}
