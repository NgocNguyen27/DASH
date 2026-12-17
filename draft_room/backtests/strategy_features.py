"""Replay all strategy signals with pre-series player and lane records."""
from draft_room.backtests.phase_features import main

if __name__ == "__main__":
    main(strategic=True)
