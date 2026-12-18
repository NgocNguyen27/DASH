"""Paths shared by the local app and analysis commands."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# Read-mostly data: the GRID import, the files built from it and the champion cache.
RUNTIME = Path(os.environ.get("LEDAR_DATA") or ROOT / ".draft-room")
GRID_DB = RUNTIME / "grid.sqlite3"
# Writable state: accounts and saved series. Hosted deployments point this at a volume.
STATE = Path(os.environ.get("LEDAR_STATE") or RUNTIME)
