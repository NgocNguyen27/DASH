"""Multipliers for forecast rank, historical demand and continuation value."""

UNIT = (1., 1., 1.)
# Selected on 6,180 actions from series ending before 2026-01-24 to agree with recorded drafts. They let
# league draft habits outweigh team and matchup evidence, and did not help the wins test.
AGREEMENT_WEIGHTS = {1: (2.5, 1.5, 1.), 2: (1.5, 1.5, 1.5),
                     3: (3., 1.5, 1.), 4: UNIT}
# Plain weights in every phase. In the chronological replays (draft_room.backtests.team_forecast) they gave up
# about two points of agreement with recorded drafts for an equal or better wins test.
PHASE_WEIGHTS = {phase: UNIT for phase in AGREEMENT_WEIGHTS}


def adjustment(forecast, demand, continuation, weights=UNIT, package=0.):
    f, d, c = weights
    return round(round(f * forecast, 3) + round(d * demand, 3) + round(c * continuation, 3) + package, 3)


def order_options(options, weights=UNIT, packages=False):
    def score(row):
        _, base, forecast, demand, future, pair, _, _ = row
        return -round(base + adjustment(forecast, demand, future, weights, pair if packages else 0.), 3)
    return sorted(options, key=score)
