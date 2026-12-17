"""Context-based retrieval and bounded reranking of eligible recommendations."""
from math import log

from draft_room.analysis.rotation import rotation_lines
from draft_room.domain.state import other

EXTRA = 8
DEPTH = 20


def retrieve(rows, limit, forecast):
    """Retain all original candidates, then add eligible missing forecast leaders."""
    roots = list(rows[:limit])
    remaining = {r["id"]: r for r in rows[limit:]}
    for cid in forecast[:DEPTH]:
        if cid in remaining:
            roots.append(remaining.pop(cid))
            if len(roots) == limit + EXTRA:
                break
    return roots


def contextual_roots(rows, limit, state, catalog, home, enemy, roles, model):
    # Predict the acting team with the same history-only view used for replies.
    forecast = []
    rotation_lines(state, catalog, home, enemy, roles, [],
                   responses={**model, "poolSide": other(state["config"]["side"])},
                   forecast=forecast, forecast_limit=DEPTH)
    roots = retrieve(rows, limit, forecast)
    ranks = {cid: i for i, cid in enumerate(forecast, 1)}
    for i, row in enumerate(roots):
        row["contextRank"] = ranks.get(row["id"])
        row["contextAdded"] = i >= limit
    return roots


def context_bonus(rank):
    # Compress the tail. The forecast can offset a weak first pass, without
    # overriding a large difference in role, team or continuation evidence.
    return round(.85 * log((DEPTH + 1) / rank) / log(DEPTH + 1), 3) if rank and 0 < rank <= DEPTH else 0.
