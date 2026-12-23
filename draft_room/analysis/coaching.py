"""Read-only coaching views for the live draft."""
from draft_room.analysis.execution import game_plan, projected_read
from draft_room.analysis.rotation import rotation_lines
from draft_room.analysis.strategic import attach_evidence
from draft_room.domain.state import blocked, other, schedule


def picks(actions, side):
    return [a["id"] for a in actions if a["kind"] == "pick" and a["side"] == side]


def live_plans(ours, theirs, ally_roles, enemy_roles, catalog, factors=((), ())):
    """Each team's plan for its locked picks. `factors` adds score factors that favor (our team, theirs)."""
    a = next(iter(ally_roles.plans(ours)), {})
    b = next(iter(enemy_roles.plans(theirs)), {})
    plans = []
    for team, rival, roles, opposite, extra in ((ours, theirs, a, b, factors[0]), (theirs, ours, b, a, factors[1])):
        plan = game_plan(team, rival, roles, opposite, catalog) if len(team) >= 2 else {}
        if plan:
            plan["strengths"] = [*plan["strengths"], *extra]
        plans.append({"locks": len(team), **plan})
    return plans


def opponent_view(state):
    config = state["config"]
    return {
        **state,
        "config": {**config, "team": config["opponent"], "opponent": config["team"],
                   "side": other(config["side"]), "comfort": [], "plannedPicks": [],
                   "preferredComposition": "", "readiness": {}, "notes": {"plan": "", "champions": {}}},
        "games": [{**game, "side": other(game["side"]),
                   "winner": "them" if game["winner"] == "us" else "us"} for game in state["games"]],
    }


def predictions(opponent, turn, options, forecast, catalog, home, enemy, roles):
    if not turn:
        return None
    before = options[0]["projectedBefore"] if options else []
    actions = [*opponent["actions"], *before]
    prefix = {**opponent, "actions": actions}
    model = (roles or {}).get("responses")
    counts = enemy["picks" if turn["kind"] == "pick" else "bans"]
    games = enemy["games" if turn["kind"] == "pick" else "ban_games"]
    ids = [row["id"] for row in forecast]
    if before:
        if model:
            rotation_lines(prefix, catalog, enemy, home, roles, [], responses=model, forecast=ids)
        else:
            denied = blocked(prefix, catalog)
            ids = sorted((cid for cid in counts if counts[cid] and cid in catalog.by_id and cid not in denied),
                         key=lambda cid: (-counts[cid], catalog.name(cid)))[:3]
    return forecast_evidence(actions, before, turn["kind"], ids, counts, games, model)


def forecast_evidence(actions, before, kind, ids, counts, games, model):
    slot = len(actions)
    previous = actions[-1]["id"] if actions else None
    rows = []
    for cid in ids:
        row = {"id": cid, "team": [counts[cid], games]}
        if model:
            for key, sample in (("slot", model["slots"][slot]),
                                ("after", model["transitions"].get(f"{slot}|{previous}", {}))):
                row[key] = [sample.get(cid, 0), sum(sample.values())]
        rows.append(row)
    return {"before": before, "previous": previous, "slot": slot + 1, "kind": kind, "rows": rows}


def pick_response(prefix, turn, row, catalog, home, enemy, roles, model):
    """Forecast their first reply in this pick phase on the proposed branch."""
    actions = [*prefix["actions"], {**turn, "id": row["id"]}]
    order = schedule(prefix["config"]["first"])
    followup = []
    continuation = iter(row["branches"][0]["moves"][1:])
    for step in order[len(actions):]:
        if step["phase"] != turn["phase"]:
            break
        if step["side"] != turn["side"]:
            state = opponent_view({**prefix, "actions": actions})
            ids = []
            rotation_lines(state, catalog, enemy, home, roles, [], responses=model, forecast=ids)
            evidence = forecast_evidence(actions, row["projectedBefore"], "pick", ids,
                                         enemy["picks"], enemy["games"], model)
            return {**evidence, "followup": followup}
        move = next(continuation, None)
        if not move:
            return {"reason": "No supported continuation for our intervening pick."}
        actions.append(move)
        followup.append(move)
    return {"reason": "The opponent has no remaining pick in this phase."}


def previews(state, turn, options, catalog, home, enemy, roles, enemy_roles):
    if not options:
        return
    config = state["config"]
    side = config["side"]
    before = options[0]["projectedBefore"]
    actions = [*state["actions"], *before]
    prefix = {**state, "actions": actions}
    missing = [row["id"] for row in options if "rotationMoves" not in row]
    model = (roles or {}).get("responses")
    coach = bool(model and config.get("phaseWeights"))
    extra = rotation_lines(prefix, catalog, home, enemy, roles, missing, responses=model, explore=True,
                           strategic=coach, packages=coach, advisory=coach) if missing else {}
    rival = picks(actions, other(side))
    denied = blocked(prefix, catalog)
    for row in options:
        cid = row["id"]
        line = extra.get(cid, {})
        if line:
            # An optional flex outside the scored shortlist is always advisory.
            attach_evidence(row, line, "")
        root = {**turn, "id": cid}
        paths = [row.get("rotationMoves", line.get("moves", [])),
                 *row.pop("rotationAlternatives", line.get("alternatives", []))]
        package = row.pop("packageMoves", None)
        worst = row.get("strategySignals", {}).get("trade", {}).get("worst")
        if package:
            paths = [package, *[moves for moves in paths if moves != package]]
        if worst and worst not in paths:
            paths.append(worst)
        row["branches"] = []
        for path in paths:
            projected = [*actions, root, *path]
            a, b = picks(projected, side), picks(projected, other(side))
            row["branches"].append({"moves": [root, *path], "package": path == package, "worst": path == worst,
                                    "ours": projected_read(a, b) if len(a) >= 2 else None,
                                    "theirs": projected_read(b, a) if len(b) >= 2 else None})
        if turn["kind"] == "pick" and model:
            row["pickResponse"] = pick_response(prefix, turn, row, catalog, home, enemy, roles, model)
        row["usage"] = [[team["picks"][cid], team["games"]] for team in (home, enemy)]
        if turn["kind"] == "ban":
            # Match an open role in a feasible lineup, including flex assignments.
            plans = enemy_roles.plans((*rival, cid))
            target = plans[0].get(cid) if plans else None
            row["banRole"] = target
            replacements = []
            for alt, count in enemy["picks"].most_common():
                if not target or alt == cid or alt in denied or alt not in catalog.by_id or count <= 0:
                    continue
                if enemy_roles.primary(alt) != target and not enemy_roles.team.get(alt, {}).get(target):
                    continue
                if any(plan.get(alt) == target for plan in enemy_roles.plans((*rival, alt))):
                    replacements.append({"id": alt, "role": target, "count": count})
            row["replacements"] = replacements
