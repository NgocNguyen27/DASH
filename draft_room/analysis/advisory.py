"""Read-only explanations of a single candidate against the visible draft prefix."""
from collections import Counter

from draft_room.analysis.composition import START, FRONT, GUARD, CLEAR, DPS
from draft_room.analysis.execution import game_plan
from draft_room.domain.champions import ROLES


def draft_patterns(state, order, model, candidates):
    """Same-slot observations in the released window. Historical suffixes are never matched."""
    actions = state["actions"]
    slot = len(actions)
    side = order[slot]["side"]
    actor = int(side != order[0]["side"])
    team = state["config"]["team"].casefold()
    last = [m["id"] for m in actions[-2:]]
    locks = {(m["side"], m["id"]) for m in actions if m["kind"] == "pick"}
    pick_slots = [i for i in range(slot) if order[i]["kind"] == "pick"]
    samples = {key: Counter() for key in ("team", "sequence", "overlap")}
    for teams, ids in model.get("context", ()):
        if teams[actor] == team:
            samples["team"][ids[slot]] += 1
        if slot >= 2 and list(ids[slot-2:slot]) == last:
            samples["sequence"][ids[slot]] += 1
        if len(locks) >= 2 and sum((order[i]["side"], ids[i]) in locks for i in pick_slots) >= 2:
            samples["overlap"][ids[slot]] += 1
    previous = Counter(m["id"] for game in state["games"] for m in game["actions"]
                       if m["kind"] == "ban" and m["side"] == game["side"])
    totals = {key: sum(counts.values()) for key, counts in samples.items()}
    for cid in candidates:
        history = {key: [counts[cid], totals[key]] for key, counts in samples.items() if counts[cid]}
        if "sequence" in history:
            history["last"] = last
        if previous[cid]:
            history["earlierBans"] = previous[cid]
        if history:
            yield cid, history


def flexibility(before, after, ours, cid):
    def possible(plans, champ):
        return [role for role in ROLES if any(p[champ] == role for p in plans)]

    # Count how many original assignments survive, independently of the new pick's own flex.
    surviving = {tuple(p[c] for c in ours) for p in after}
    narrowed = {c: possible(after, c) for c in ours if possible(before, c) != possible(after, c)}
    return {"before": len(before), "after": len(after), "surviving": len(surviving),
            "roles": possible(after, cid), "narrowed": narrowed}


def composition_change(ours, rival, before, after, enemy, catalog):
    tools = {"Engage": START, "Frontline": FRONT, "Protection": GUARD,
             "Wave clear": CLEAR, "Sustained damage": DPS}
    change = {"tools": {label: len(group.intersection(ours[:-1])) for label, group in tools.items()
                        if ours[-1] in group}}
    if len(ours) >= 2:
        new = game_plan(ours, rival, after, enemy, catalog)
        old = game_plan(ours[:-1], rival, before, enemy, catalog) if len(ours) >= 3 else None
        change.update(plan=new["title"], execution=new["execution"], call=new["plan"],
                      risks=new["risks"][:2])
        if old:
            change.update(previous=old["title"], difficulty=old["execution"],
                          resolved=[r for r in old["risks"] if r not in new["risks"]])
    return change if change["tools"] or "plan" in change else None


def pool_pressure(cid, record, profiles, planner, rival, available):
    role = record["role"]
    counts = Counter(champ for champ, _ in profiles[record["index"]])
    alternatives = [(c, n) for c, n in counts.most_common()
                    if c != cid and c in available and any(p[c] == role for p in planner.plans((*rival, c)))]
    return {"role": role, "index": record["index"], "games": counts[cid],
            "remaining": len(alternatives), "alternatives": alternatives[:3]}


def explain(lines, state, order, picks, planners, pool, model, catalog):
    histories = dict(draft_patterns(state, order, model, lines))
    ours, rival = picks
    ally, enemy = planners
    before = ally.plans(ours)
    enemy_plan = next(iter(enemy.plans(rival)), {})
    available = set(pool)
    profiles = model.get("profiles", {}).get(state["config"]["opponent"].casefold(), [])
    pick = order[len(state["actions"])]["kind"] == "pick"
    for cid, line in lines.items():
        info = line.setdefault("advisory", {})
        if cid in histories:
            info["history"] = histories[cid]
        if pick:
            after = ally.plans((*ours, cid))
            if before and after:
                info["flex"] = flexibility(before, after, ours, cid)
                change = composition_change((*ours, cid), rival, before[0], after[0], enemy_plan, catalog)
                if change:
                    info["composition"] = change
        elif record := line.get("strategy", {}).get("proficiency"):
            info["pressure"] = pool_pressure(cid, record, profiles, enemy, rival, available)
