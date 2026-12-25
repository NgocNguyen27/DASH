# DASH

**Draft Analytics & Scouting Hub for League of Legends**

DASH takes a coaching staff from "who are we playing?" to "here is what each player does in the first ten minutes". It reads the opponent's past games, helps you draft against them under Fearless rules, and turns the locked draft into a plan you can print.

Built for Category 2 (Macro Scouting & Draft Management) of the Cloud9 × JetBrains hackathon. DASH is an unofficial fan project and is not endorsed by Riot Games. See [Legal](#legal).

## What it does

1. **Opponent report.** Before the first ban: which champions they take when they can, who plays them, whether they win with them, what they ban, how deep each player's pool is, and which side to choose.
2. **Your staff's input.** Set the five starters, mark each player's champions as ready, situational or not practised, add scrim picks with no official games, and write notes. Readiness changes our suggestions. Notes appear on the cards and in the briefing.
3. **Draft.** Three suggestions per turn, each with at most three reasons and the trade-offs. The centre panel compares both drafts on one bar, and each team's composition panel lists that lineup's strengths and main risk.
4. **Game plan.** One lane for the jungler to play for, one to cover, one to leave alone. Then lane matchups, opponent roams, objectives, and a one-page sheet with up to three instructions per player.
5. **Series review.** After each game: what they showed, what is still open, what Fearless has locked, and whose pool is running thin.

## How far to trust it

- Every read shows its sample size. Lanes are called *clear edge*, *leaning*, *even* or *not enough data*.
- In a replay of 2026 games using only earlier games as evidence, clear lane edges were right in 65 of 82 lanes and leans in 137 of 226.
- Suggestions are measured against what pro teams picked and banned, not against wins. No replay shows that following them wins more games, and the app marks its draft benefit as uncertain.
- We tested ranking bans by how often a team picks a champion when it is open. It did not predict recorded bans better, so it is shown as evidence and carries no weight.

[Methodology and backtests](docs/METHODOLOGY.md) has every experiment, including the ones that failed.

## Run it

Needs Python 3.11 or newer. It has one dependency, `zstandard`.

```powershell
python -m pip install -r requirements.txt
$env:LEDAR_ACCOUNTS = '{"coach": "<password>"}'
python app.py
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765) and sign in. DASH needs GRID match data to start a series. The data is not in this repository: its licence forbids redistribution. [Setup, data and hosting](docs/SETUP.md) shows how to import it from the hackathon starter, and [the user guide](docs/GUIDE.md) walks through a series.

Run the tests with `python -m unittest`.

## Project structure

- `draft_room/domain/` defines the champion catalog and draft rules.
- `draft_room/analysis/` scores draft options, builds the opponent report and writes the game plan.
- `draft_room/grid/` imports GRID data and builds scouting and model artifacts.
- `draft_room/backtests/` replays historical drafts and evaluates ranking policies.
- `draft_room/web/` serves the app and handles accounts. `web/` contains the browser modules and assets.
- `tests/` covers draft workflows, scouting, match prep and accounts.

## Legal

The code is available under the [MIT licence](LICENSE). The licence does not cover match data, team names, logos or Riot assets.

DASH isn't endorsed by Riot Games and doesn't reflect the views or opinions of Riot Games or anyone officially involved in producing or managing Riot Games properties. Riot Games, and all associated properties are trademarks or registered trademarks of Riot Games, Inc.

DASH was created under Riot Games' "Legal Jibber Jabber" policy using assets owned by Riot Games. Riot Games does not endorse or sponsor this project.

Team names and logos belong to their respective organizations. Match data comes from the hackathon's GRID starter and is not included in this repository. GRID event files are © GRID eSports GmbH and Riot Games, Inc.; the rest of the starter is © Cloud9 Esports, Inc.

The interface uses the [DM Sans](https://fonts.google.com/specimen/DM+Sans) and [Geist](https://fonts.google.com/specimen/Geist) fonts under the SIL Open Font License.
