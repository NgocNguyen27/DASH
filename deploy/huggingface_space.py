"""Publish DASH, with its built scouting data, to a Hugging Face Docker Space.

Sign in first with `hf auth login` (a token with write access), then run from the project root:

    python deploy/huggingface_space.py --space your-name/DASH

The Space receives the Dockerfile, the app code and the built data listed in .dockerignore. Raw GRID files are never
uploaded, but the built data is derived from them, and the GRID starter license forbids re-hosting such derivatives
for third parties. The Space is therefore private unless you pass --public --data-permission-confirmed, which you
should only do with written permission from the organizers. Add a Space secret LEDAR_ACCOUNTS, such as {"coach": "...", "judge-demo": "..."}, to create
sign-in accounts at startup.
"""

import argparse
from pathlib import Path
import re
import shutil
import tempfile

ROOT = Path(__file__).resolve().parent.parent
DATA = ["grid.sqlite3", "grid.team-regions.json", "champions.json", "grid-scouting.json", "grid-responses.json",
        "grid-role-scouting.json", "grid-macro-scouting.json", "grid-draft-model.json", "grid-rank-weights.json",
        "grid-final-rank-weights.json"]
FILES = ["Dockerfile", "requirements.txt", "app.py", "COACHING.md"]
FOLDERS = ["draft_room", "web"]


def space_card(github):
    return f"""---
title: DASH
emoji: 🎯
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 7860
pinned: false
short_description: Draft Analytics & Scouting Hub for League of Legends
---

# DASH

**Draft Analytics & Scouting Hub for League of Legends**

A tournament draft rehearsal workspace with GRID-based scouting, built for the Cloud9 × JetBrains Sky's The Limit 2026
hackathon. Source code: {github}

Accounts and saved series reset when the Space restarts.

DASH is an unofficial fan project and is not endorsed by Riot Games, Cloud9 or JetBrains. DASH isn't endorsed by
Riot Games and doesn't reflect the views or opinions of Riot Games or anyone officially involved in producing or
managing Riot Games properties. Riot Games, and all associated properties are trademarks or registered trademarks of
Riot Games, Inc. Match data © GRID eSports GmbH and Riot Games, Inc., and Cloud9 Esports, Inc. Team names and logos
belong to their respective organizations.
"""


def stage(target, github):
    missing = [name for name in DATA if not (ROOT / ".draft-room" / name).is_file()]
    if missing:
        raise SystemExit("Build the local GRID data first. Missing: " + ", ".join(missing))
    for name in FILES:
        shutil.copy2(ROOT / name, target / name)
    for name in FOLDERS:
        shutil.copytree(ROOT / name, target / name, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (target / ".draft-room").mkdir()
    for name in DATA:
        shutil.copy2(ROOT / ".draft-room" / name, target / ".draft-room" / name)
    (target / "README.md").write_text(space_card(github), encoding="utf-8")


def space_host(api, repo_id):
    host = getattr(api.space_info(repo_id), "host", None)
    if host:
        return host.rstrip("/")
    owner, name = repo_id.split("/")
    return "https://" + re.sub(r"[^a-z0-9-]", "-", f"{owner}-{name}".lower()) + ".hf.space"


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--space", required=True, help="Space ID, such as your-name/DASH.")
    parser.add_argument("--public", action="store_true",
                        help="Make the Space, including its built GRID data, public. Needs --data-permission-confirmed.")
    parser.add_argument("--data-permission-confirmed", action="store_true",
                        help="Confirm that you hold written permission to share the GRID-derived data publicly.")
    parser.add_argument("--github", default="https://github.com/NgocNguyen27/DASH")
    args = parser.parse_args()
    if args.public and not args.data_permission_confirmed:
        parser.error("a public Space exposes GRID-derived data, which the starter license forbids. "
                     "Add --data-permission-confirmed only if the organizers gave you written permission.")
    try:
        from huggingface_hub import HfApi
    except ImportError:
        raise SystemExit("Install the Hugging Face client first: python -m pip install -U huggingface_hub") from None
    api = HfApi()
    api.create_repo(args.space, repo_type="space", space_sdk="docker", private=not args.public, exist_ok=True)
    # exist_ok leaves an existing Space's visibility alone, so refuse to upload the data to one that is already public.
    if not args.public and not api.space_info(args.space).private:
        raise SystemExit(f"{args.space} is public. Make it private in its settings, then run this again.")
    origin = space_host(api, args.space)
    settings = {"LEDAR_PUBLIC_ORIGIN": origin, "LEDAR_TRUST_PROXY": "1",
                "LEDAR_FRAME_ANCESTORS": "https://huggingface.co"}
    for key, value in settings.items():
        api.add_space_variable(args.space, key, value)
    with tempfile.TemporaryDirectory() as temp:
        target = Path(temp)
        stage(target, args.github)
        api.upload_folder(folder_path=target, repo_id=args.space, repo_type="space",
                          commit_message="Deploy DASH",
                          delete_patterns=["draft_room/**", "web/**", ".draft-room/**"])
    print(f"Uploaded. The Space builds now: https://huggingface.co/spaces/{args.space}")
    print(f"App address: {origin}")


if __name__ == "__main__":
    main()
