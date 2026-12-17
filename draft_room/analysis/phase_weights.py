"""Frozen multipliers for forecast rank, historical demand and continuation value."""

UNIT = (1., 1., 1.)
# Selected on 6,180 actions from series ending before 2026-01-24.
PHASE_WEIGHTS = {1: (2.5, 1.5, 1.), 2: (1.5, 1.5, 1.5),
                 3: (3., 1.5, 1.), 4: UNIT}


def adjustment(forecast, demand, continuation, weights=UNIT, package=0.):
    f, d, c = weights
    return round(round(f * forecast, 3) + round(d * demand, 3) + round(c * continuation, 3) + package, 3)


def order_options(options, weights=UNIT, packages=False):
    def score(row):
        _, base, forecast, demand, future, pair, _, _ = row
        return -round(base + adjustment(forecast, demand, future, weights, pair if packages else 0.), 3)
    return sorted(options, key=score)
