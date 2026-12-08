"""Logo reference data and regions inferred from GRID's regional events."""

from collections import Counter
import csv
import json
from pathlib import Path

from draft_room.artifacts import save_json

BRANDING = json.loads(Path(__file__).with_name("team_branding.json").read_text(encoding="utf-8"))
REGIONS = {
    "lcs": "North America", "lta north": "North America", "nacl": "North America", "lrn": "North America",
    "lec": "Europe", "emea masters": "Europe",
    "lck": "Korea", "lck challengers": "Korea",
    "cblol": "South America", "lta south": "South America", "lrs": "South America",
    "lpl": "China", "ldl": "China",
    "lcp": "Asia-Pacific", "pcs": "Asia-Pacific", "ljl": "Asia-Pacific", "vcs": "Asia-Pacific",
}


def write_team_regions(root, database):
    regions = {}
    with (root / "meta/teams.csv").open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            name = row.get("name")
            if row.get("title", "lol") != "lol" or not name:
                continue
            events = (row.get("events") or "").split(";")
            leagues = (event.strip().partition(" - ")[0].casefold() for event in events)
            counts = Counter(REGIONS[league] for league in leagues if league in REGIONS).most_common(2)
            if counts and (len(counts) == 1 or counts[0][1] > counts[1][1]):
                regions[name.casefold()] = counts[0][0]
    save_json(database.with_suffix(".team-regions.json"), regions)
    return len(regions)


def team_directory(imported, database):
    try:
        regions = json.loads(database.with_suffix(".team-regions.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        regions = {}
    if not isinstance(regions, dict):
        regions = {}
    brands = {name.casefold(): info for name, info in BRANDING.items()}
    names = {name.casefold(): name for name in (*BRANDING, *imported)}
    teams = []
    for key, name in names.items():
        brand = brands.get(key, {})
        region = regions.get(key)
        teams.append({"name": name, "region": region if isinstance(region, str) else brand.get("region", ""),
                      "logo": brand.get("logo", "")})
    return teams
