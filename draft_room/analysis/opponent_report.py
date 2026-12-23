"""The report a coach reads before the first ban: what the opponent wants, bans and relies on.

Everything here is counted from past GRID games. Target bans are a scouting suggestion with their evidence, kept
apart from the draft engine's ban ranking: replays did not show that ranking bans by "picked when open" agrees
better with pro bans (see backtests.ban_open_rate), but a coach still wants to see it.
"""
from collections import Counter, defaultdict
from contextlib import closing
import sqlite3

from draft_room.analysis.composition import evaluate
from draft_room.analysis.game_patterns import archive_view, objective_card, team_rows, vision_cards
from draft_room.analysis.open_rates import RECENT_GAMES, team_open_rates, threat
from draft_room.analysis.prep import player_history
from draft_room.domain.champions import ROLES
from draft_room.domain.state import blocked, other

PRIORITIES, TARGETS, BANS, PLAYER_GAMES = 8, 3, 6, 30
# A champion must have been open and picked this often before it can be a target.
MIN_OPEN, MIN_PICKED = 4, 3
# Games at an even result added to each win rate, so 3-0 does not outrank 9-3.
WIN_PRIOR = 6
# One champion filling this share of a player's games makes a ban hurt that player.
RELIES = .25
SIDE_PRIOR = 10


def rate(wins, games, prior=WIN_PRIOR):
    return (wins + prior / 2) / (games + prior)


def plural(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def side_record(rows):
    record = {side: [0, 0] for side in ("blue", "red")}
    for row in rows:
        if row.get("side") in record:
            record[row["side"]][0] += bool(row["win"])
            record[row["side"]][1] += 1
    return {side: {"wins": wins, "games": games} for side, (wins, games) in record.items()}


def side_advice(ours, theirs):
    """Our better side, from our record there and theirs on the other one."""
    def value(side):
        us, them = ours[side], theirs[other(side)]
        return (rate(us["wins"], us["games"], SIDE_PRIOR) + 1 - rate(them["wins"], them["games"], SIDE_PRIOR)) / 2

    if min(ours[side]["games"] + theirs[other(side)]["games"] for side in ours) < SIDE_PRIOR:
        return {"side": None, "text": "Too few games to prefer a side."}
    blue, red = value("blue"), value("red")
    best = "blue" if blue >= red else "red"
    gap = abs(blue - red)
    us, them = ours[best], theirs[other(best)]
    evidence = (f"we have won {us['wins']} of {us['games']} on {best}, and they have won {them['wins']} of "
                f"{them['games']} on {other(best)}")
    if gap < .03:
        return {"side": None, "text": f"No clear side preference. Choose draft order first. On {best}, {evidence}."}
    return {"side": best, "text": f"Take {best} side when we choose: {evidence}."}


def player_card(archive, role, name):
    games = player_history(archive, name)[:PLAYER_GAMES] if name else []
    counts, wins = Counter(), Counter()
    for row, _, cid in games:
        counts[cid] += 1
        wins[cid] += bool(row["win"])
    top = [{"id": cid, "games": n, "wins": wins[cid]} for cid, n in counts.most_common(5)]
    card = {"role": role, "name": name or "", "games": len(games), "champions": len(counts), "top": top,
            "last": games[0][0]["day"] if games else "", "reliesOn": None,
            "records": {cid: [wins[cid], n] for cid, n in counts.items()}}
    if len(games) >= 10 and top[0]["games"] / len(games) >= RELIES:
        card["reliesOn"] = top[0]["id"]
    return card


def team_players(rows):
    """{role: names that played it for the team}, latest appearance first when rows are newest first."""
    found = {role: {} for role in ROLES}
    for row in rows:
        for role, info in (row.get("players") or {}).items():
            if role in ROLES and isinstance(info, dict) and (name := str(info.get("name") or "").strip()):
                found[role].setdefault(name.casefold(), name)
    return {role: list(names.values()) for role, names in found.items()}


def lineup(rows, overrides):
    """Newest recorded name per role, with the coach's changes on top."""
    names = {}
    for row in rows:
        for role, info in (row.get("players") or {}).items():
            if role in ROLES and isinstance(info, dict) and str(info.get("name") or "").strip():
                names.setdefault(role, info["name"].strip())
        if len(names) == len(ROLES):
            break
    return {role: (overrides or {}).get(role) or names.get(role, "") for role in ROLES}


def head_to_head(rows, opponent):
    games = [row for row in rows if row["opponent"].casefold() == opponent.casefold()]
    return {"games": len(games), "wins": sum(bool(row["win"]) for row in games), "sides": side_record(games),
            "last": games[0]["day"] if games else "",
            "recent": [{"day": row["day"], "win": bool(row["win"]), "side": row.get("side")} for row in games[:5]]}


def ban_counts(db, team, catalog, limit=RECENT_GAMES):
    games = [row[0] for row in db.execute(
        """SELECT id FROM games WHERE (team1=? OR team2=?) AND ban_feed=1 ORDER BY played DESC, number DESC LIMIT ?""",
        (team, team, limit))]
    counts = Counter()
    if games:
        marks = ",".join("?" for _ in games)
        for (champion,) in db.execute(
                f"SELECT champion FROM moves WHERE team=? AND kind='ban' AND game IN ({marks})", (team, *games)):
            counts[catalog.resolve(champion) or champion] += 1
    return counts, len(games)


def habits(archive, opponent):
    view = archive_view(archive)
    pairs, base = view["pairs"], view["base"]
    if not base:
        return []
    cards = []
    recent = team_rows(pairs, opponent, recent=True)[:20]
    lanes = Counter(row["profile"]["jungle"]["firstLane"] for row in recent
                    if (row["profile"].get("jungle") or {}).get("firstLane"))
    if sum(lanes.values()) >= 5:
        lane, hits = lanes.most_common(1)[0]
        total = sum(lanes.values())
        clear = hits / total >= .5
        cards.append({"title": f"Jungle shows {lane.lower()} first most often" if clear else "Jungle has no fixed first lane",
                      "action": (f"Ward the {lane.lower()} side before the first clear ends." if clear
                                 else "Track the start each game rather than guessing a lane."),
                      "evidence": [" · ".join(f"{name} {count}/{total}" for name, count in lanes.most_common())],
                      "games": total})
    if card := objective_card(pairs, base, opponent, opposing=True):
        cards.append({key: card[key] for key in ("title", "action", "evidence", "games")})
    cards += [{key: card.get(key) for key in ("title", "action", "evidence", "games")}
              for card in vision_cards(pairs, base, opponent, opposing=True) if not card.get("quiet")][:1]
    return cards


def build_report(state, catalog, db_path, archive):
    """Scouting for the configured opponent. Champions locked by Fearless are marked and never targeted."""
    config = state["config"]
    team, opponent = config["team"], config["opponent"]
    ours = sorted((row for row in archive or () if row["team"].casefold() == team.casefold()),
                  key=lambda row: (row["day"], row["game"]), reverse=True)
    theirs = sorted((row for row in archive or () if row["team"].casefold() == opponent.casefold()),
                    key=lambda row: (row["day"], row["game"]), reverse=True)
    if not theirs or not db_path.is_file():
        return {"ready": False, "team": team, "opponent": opponent,
                "message": f"No GRID games for {opponent} yet. Import their matches to build this report."}
    with closing(sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)) as db:
        opened = team_open_rates(db, opponent, catalog)
        our_opened = team_open_rates(db, team, catalog)
        bans, ban_games = ban_counts(db, opponent, catalog)
    unavailable = blocked({**state, "actions": []}, catalog)
    recent = theirs[:RECENT_GAMES]
    overall = [sum(bool(row["win"]) for row in recent), len(recent)]
    records, roles = defaultdict(lambda: [0, 0]), defaultdict(Counter)
    for row in recent:
        for role, cid in (row.get("roles") or {}).items():
            records[cid][0] += bool(row["win"])
            records[cid][1] += 1
            roles[cid][role] += 1
    names = lineup(theirs, (config.get("roster") or {}).get("opponent"))
    players = [player_card(archive, role, names[role]) for role in ROLES]
    by_role = {card["role"]: card for card in players}

    def entry(cid):
        picked, available = opened[cid]
        wins, games = records[cid]
        role = roles[cid].most_common(1)[0][0] if roles[cid] else None
        our_picked, our_open = our_opened.get(cid, (0, 0))
        return {"id": cid, "picked": picked, "open": available, "wins": wins, "games": games, "role": role,
                "player": names.get(role, "") if role else "", "blocked": unavailable.get(cid, ""),
                "ourPicked": our_picked, "ourOpen": our_open}

    ranked = sorted((cid for cid, (picked, available) in opened.items() if available >= MIN_OPEN and picked >= 2),
                    key=lambda cid: (-threat(opened[cid]), catalog.name(cid)))
    priorities = [entry(cid) for cid in ranked[:PRIORITIES]]

    def target_value(row):
        lift = rate(row["wins"], row["games"]) - rate(*overall)
        card = by_role.get(row["role"])
        reliance = next((top["games"] / card["games"] for top in (card or {}).get("top", [])
                         if top["id"] == row["id"]), 0) if card and card["games"] else 0
        # A champion we want ourselves is worth less as a ban.
        cost = row["ourPicked"] / (row["ourOpen"] + 6) if row["ourOpen"] else 0
        return threat(opened[row["id"]]) + .5 * lift + .5 * reliance - .4 * cost

    targets = []
    pool = [entry(cid) for cid in ranked if opened[cid][0] >= MIN_PICKED and cid not in unavailable]
    for row in sorted(pool, key=lambda row: (-target_value(row), catalog.name(row["id"])))[:TARGETS]:
        evidence = [f"Picked in {row['picked']} of the {row['open']} recent games it was open."]
        if row["games"]:
            evidence.append(f"They won {row['wins']} of {row['games']} with it. Overall they won {overall[0]} of "
                            f"{overall[1]}.")
        card = by_role.get(row["role"])
        used = next((top for top in (card or {}).get("top", []) if top["id"] == row["id"]), None)
        if used and card["games"] >= 10:
            evidence.append(f"{card['name']} played it in {used['games']} of their last {card['games']} games.")
        if row["ourPicked"] >= 3 and row["ourPicked"] / row["ourOpen"] >= .2:
            evidence.append(f"Cost: we picked it in {row['ourPicked']} of {row['ourOpen']} when it was open.")
        targets.append({**row, "evidence": evidence, "small": row["open"] < 8})
    records_by_side = side_record(ours), side_record(theirs)
    newest = max(row["day"] for row in archive)
    our_names = lineup(ours, (config.get("roster") or {}).get("team"))
    report = {"ready": True, "team": team, "opponent": opponent, "games": len(recent), "wins": overall[0],
              "lastPlayed": theirs[0]["day"], "lastPatch": theirs[0].get("patch", ""), "dataThrough": newest,
              "targets": targets, "priorities": priorities,
              "bans": [{"id": cid, "count": count, "games": ban_games} for cid, count in bans.most_common(BANS)],
              "players": players, "ourPlayers": [player_card(archive, role, our_names[role]) for role in ROLES],
              "sides": {"ours": records_by_side[0], "theirs": records_by_side[1],
                        "advice": side_advice(*records_by_side)},
              "headToHead": head_to_head(ours, opponent), "habits": habits(archive, opponent),
              "names": {"team": team_players(ours), "opponent": team_players(theirs)}}
    report["review"] = series_review(state, catalog, report) if state["games"] else None
    return report


def series_review(state, catalog, report):
    """What the finished games showed, what is locked now, and what to change next game."""
    config = state["config"]
    games = []
    known = {row["id"]: row for row in report["priorities"]}
    scouted = {top["id"] for card in report["players"] for top in card["top"]} | set(known)
    their_bans, our_bans = Counter(), Counter()
    for number, game in enumerate(state["games"], 1):
        picks = {side: [move["id"] for move in game["actions"] if move["kind"] == "pick" and move["side"] == side]
                 for side in ("blue", "red")}
        ours, theirs = picks[game["side"]], picks[other(game["side"])]
        for move in game["actions"]:
            if move["kind"] == "ban" and move["id"]:
                (our_bans if move["side"] == game["side"] else their_bans)[move["id"]] += 1
        fresh = [cid for cid in theirs if cid not in scouted]
        games.append({"number": number, "won": game["winner"] == "us", "side": game["side"], "ours": ours,
                      "theirs": theirs, "ourPlan": evaluate(frozenset(ours), frozenset(theirs)).plan,
                      "theirPlan": evaluate(frozenset(theirs), frozenset(ours)).plan, "unexpected": fresh})
    total = len(games)
    locked = blocked({**state, "actions": []}, catalog)
    names = catalog.name
    used = {cid for game in games for cid in (*game["ours"], *game["theirs"])}
    left = [row for row in report["priorities"] if row["id"] not in locked]
    thin = []
    for owner, cards in (("ours", report["ourPlayers"]), ("theirs", report["players"])):
        for card in cards:
            open_picks = [top["id"] for top in card["top"] if top["id"] not in locked]
            if config["fearless"] and card["top"] and len(open_picks) <= len(card["top"]) - 2:
                thin.append({"owner": owner, "role": card["role"], "name": card["name"], "left": open_picks})
    changes = []
    if left:
        row = left[0]
        changes.append(f"{names(row['id'])} is still open. They picked it in {row['picked']} of {row['open']} when "
                       "they could, so ban it or take it early.")
    repeated = [cid for cid, count in their_bans.most_common() if count == total and cid not in used]
    if total >= 2 and repeated:
        changes.append(f"They banned {', '.join(names(cid) for cid in repeated[:3])} every game. Don't build the "
                       "next plan around " + ("it." if len(repeated[:3]) == 1 else "them."))
    for cid in (cid for cid, count in our_bans.items() if count == total >= 2 and cid not in known):
        changes.append(f"We have spent a ban on {names(cid)} each game, and it is not among their priorities. "
                       + (f"Consider {names(report['targets'][0]['id'])} instead." if report["targets"] else ""))
        break
    last = games[-1]
    if not last["won"]:
        changes.append(f"Our {last['ourPlan'].lower()} draft lost to {last['theirPlan'].lower()}. Decide whether to "
                       "answer that plan or change ours before the next first ban.")
    for item in [item for item in thin if item["owner"] == "theirs"][:1]:
        changes.append(f"{item['name'] or 'Their ' + item['role'].lower()} has "
                       f"{plural(len(item['left']), 'usual champion')} left ({item['role'].lower()}). Target that role "
                       "with the second bans.")
    # Later Fearless games force both teams off their usual picks, so only one or two new ones mean something.
    if 0 < len(last["unexpected"]) <= 2:
        changes.append(f"They showed {', '.join(names(cid) for cid in last['unexpected'])}, outside their usual "
                       "picks. Ask what it was for before repeating our draft.")
    return {"games": games, "locked": [cid for cid, reason in locked.items() if reason.startswith("Fearless")],
            "stillOpen": [row["id"] for row in left[:5]], "thin": thin, "changes": changes[:5]}
