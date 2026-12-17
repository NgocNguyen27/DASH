"""Extract tuning data without opening the holdout feature file."""
from draft_room.backtests.phase_features import main

if __name__ == "__main__":
    main(validation=True)
