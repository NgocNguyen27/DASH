"""How often a team picks a champion when it actually could: "picked when open".

A plain pick rate hides the champions opponents respect most. A champion that is banned in most games is
rarely picked, so it looks unpopular. Here a game counts only when the champion was open to the team: not
banned by either side, not taken by the other team, and not locked by an earlier Fearless game.
"""
from collections import Counter, defaultdict

RECENT_GAMES = 36
# Pull small samples toward the rate of an ordinary meta champion, as if this many open games agreed.
PRIOR_GAMES, PRIOR_RATE = 6, .1
# Riot extended Full Fearless to the archived leagues from their 2025 second split.
FEARLESS_FROM = "2025-03-29"


def open_games(moves, team, prior_picks=()):
    """One game's (picked, closed) champions for a team, from (team, kind, champion) moves."""
    picked = {cid for name, kind, cid in moves if kind == "pick" and name == team}
    closed = {cid for name, kind, cid in moves if kind == "ban" or name != team}
    locked = set(prior_picks)
    # A repeated pick shows that the series was not played with Fearless locks.
    if not locked & {cid for _, kind, cid in moves if kind == "pick"}:
        closed |= locked
    return picked, closed - picked


def count_open(games):
    """Totals over (picked, closed) games: {champion: (picked, open)} for every champion the team picked."""
    games = list(games)
    picks, closed = Counter(), Counter()
    for own, shut in games:
        picks.update(own)
        closed.update(shut)
    return {cid: (n, len(games) - closed[cid]) for cid, n in picks.items()}


def threat(record):
    """Shrunk picked-when-open rate above an ordinary champion's, from 0 up."""
    if not record:
        return 0.
    picked, available = record
    return max(0., (picked + PRIOR_GAMES * PRIOR_RATE) / (available + PRIOR_GAMES) - PRIOR_RATE)


def series_locks(rows):
    """Champions already picked in earlier games of each series: {game id: champions}.

    `rows` holds (game, series, number, day, picks) for every game of the series involved.
    """
    by_series = defaultdict(list)
    for game, series, number, day, picks in rows:
        by_series[series].append((number, game, day, set(picks)))
    locks = {}
    for games in by_series.values():
        used = set()
        for _, game, day, picks in sorted(games, key=lambda row: row[:2]):
            locks[game] = set(used) if day >= FEARLESS_FROM else set()
            used |= picks
    return locks


def team_open_rates(db, team, catalog, *, before=None, limit=RECENT_GAMES):
    """A team's {champion: (picked, open)} over its most recent games with a complete ban log."""
    key = team.casefold()
    games = db.execute(
        """SELECT id, series, number, played FROM games WHERE (team1=? OR team2=?) AND ban_feed=1 AND played<?
           ORDER BY played DESC, number DESC LIMIT ?""", (team, team, before or "9999", limit)).fetchall()
    if not games:
        return {}
    marks = ",".join("?" for _ in games)
    series = [row[1] for row in games]
    moves = defaultdict(list)
    for game, name, kind, champion in db.execute(
            f"""SELECT m.game, m.team, m.kind, m.champion FROM moves m JOIN games g ON g.id=m.game
                WHERE g.series IN ({marks})""", series):
        moves[game].append((name.casefold(), kind, catalog.resolve(champion) or champion))
    every = db.execute(f"SELECT id, series, number, played FROM games WHERE series IN ({marks})", series).fetchall()
    locks = series_locks((row[0], row[1], row[2], row[3][:10],
                          [cid for _, kind, cid in moves[row[0]] if kind == "pick"]) for row in every)
    return count_open(open_games(moves[row[0]], key, locks.get(row[0], ())) for row in games)
