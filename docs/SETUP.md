# Setup, data and hosting

Back to the [README](../README.md). Run every command from the project root.

## Run in PyCharm

Open this folder and select a Python 3.11+ interpreter. In the PyCharm terminal:

```powershell
python -m pip install -r requirements.txt
python app.py
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765). Keep the Python process running. Use `python app.py --port 8766` for a port conflict. Use the printed address to open the app.

DASH can score both teams concurrently when projected draft outcomes affect both rankings. Use `python app.py --analysis-workers 1` to score serially.

The app fetches Riot's Data Dragon catalog and uses Riot's CDN for champion icons. If Riot is unreachable, it uses its on-device cache or an offline roster with initials.

There is no public sign-up. To create or reset accounts, list them as JSON before starting the app. Each password needs 8 to 128 characters. Listed accounts are created, or their passwords reset, at every start. Others are kept.

```powershell
$env:LEDAR_ACCOUNTS = '{"coach": "<password>", "judge-demo": "<password>"}'
python app.py
```

You can also add or reset one account from a terminal with `python -m draft_room.web.accounts set-password coach`, which asks for the password. `python -m draft_room.web.accounts list` lists usernames.

DASH scouts from GRID match data only. Until the data is built, match settings explain how to import it and no series can start.

## Build the GRID data

The app never reads raw GRID files while it runs. A one-time import loads them into `.draft-room/grid.sqlite3`, and the build commands turn that database into the scouting files the app loads at startup. Run every command from the project root, in this order. The examples assume the GRID starter is cloned next to this project as `..\stl-hackathon-2026-grid-starter`.

**0. Get the data and cache the champion list.** Clone the GRID starter under a license that permits your use, then start the app once while online so it caches the current Data Dragon champion list in `.draft-room/champions.json`. Stop it with Ctrl+C. The build commands use that list.

```powershell
git clone https://github.com/cloud9esports/stl-hackathon-2026-grid-starter ..\stl-hackathon-2026-grid-starter
python app.py
```

**1. Import the match history into SQLite.** `--max-series 0` loads every series. Add `--team 'Cloud9 Kia'` (repeatable) to limit the import to some teams.

```powershell
python -m draft_room.grid.history ..\stl-hackathon-2026-grid-starter --max-series 0
```

**2. Build the scouting files.** Each command reads the database and the matching raw files, then writes one file to `.draft-room`.

```powershell
python -m draft_room.grid.scouting ..\stl-hackathon-2026-grid-starter
python -m draft_room.grid.lane_scouting ..\stl-hackathon-2026-grid-starter --sample-series 60
python -m draft_room.grid.responses ..\stl-hackathon-2026-grid-starter
python -m draft_room.grid.macro_scouting ..\stl-hackathon-2026-grid-starter --workers 6
python -m draft_room.grid.evaluate ..\stl-hackathon-2026-grid-starter --save-model
```

**3. Tune the ranking weights.** Run them in this order: the second step reads the weights the first one saves. Both replay the whole archive and take longer than the other steps.

```powershell
python -m draft_room.backtests.tune_ranking ..\stl-hackathon-2026-grid-starter --save-weights
python -m draft_room.backtests.outcome_ranking ..\stl-hackathon-2026-grid-starter --save-weights
```

**4. Restart the app.** The teams from the import appear in match settings.

| Step | Writes | Used by the app for |
| --- | --- | --- |
| `grid.history` | `grid.sqlite3`, `grid.team-regions.json` | Team list and regions, each team's draft history |
| `grid.scouting` | `grid-scouting.json` | Win records, pairings and lane matchups on cards and in **Why?** |
| `grid.lane_scouting` | `grid-role-scouting.json` | Lane assignment, flex lanes, jungle attention |
| `grid.responses` | `grid-responses.json` | Player pools, opponent forecast, history-based ranking |
| `grid.macro_scouting` | `grid-macro-scouting.json` | Game plan panel and map |
| `grid.evaluate --save-model` | `grid-draft-model.json` | Draft edge and win outlook |
| `tune_ranking --save-weights` | `grid-rank-weights.json` | Ban and pick ranking weights |
| `outcome_ranking --save-weights` | `grid-final-rank-weights.json` | Final pick rank weights |

Every built file records which database it came from. After a new import, rebuild all of them: the app ignores a file built from a different database and falls back to simpler logic for that feature. Once the files are built, the app no longer needs the raw GRID folder, but rebuilding does. The backtests later in this README also read the raw folder.

## Import GRID history

DASH uses GRID match history only. Use a GRID checkout under a license that permits your use. The hackathon starter license was tied to the event period, including judging. Check your rights before using event data after that period. Keep the checkout outside the project, and keep the generated database in its ignored runtime directory.

```powershell
python -m draft_room.grid.history ..\stl-hackathon-2026-grid-starter --team 'Cloud9 Kia' --team 'FlyQuest' --max-series 40
```

To load every team in the checkout, run the same command with no `--team` filters and `--max-series 0`.

The importer reads the series index and completed, valid game and roster metadata. It also reads Zstandard event feeds for bans when available. Games without a complete ban log still count for pick analysis. Re-importing a series replaces its entries. Restart the app. Pick either team from the region-grouped roster in **Match settings** and save to load their respective scouting histories. Changing teams during an active series asks before clearing the draft and series results. The two teams can be from different leagues or have zero head-to-head games.

Team regions come from the regional competitions listed in GRID metadata. To refresh those regions for an existing import, run `python -m draft_room.grid.history ..\stl-hackathon-2026-grid-starter --team-directory-only`. This preserves the match database and its generated scouting artifacts.

Scouting uses up to 36 recent games per team and prefers the configured map side with at least eight games. The candidate shortlist weighs recent pick frequency, champions marked ready, roles, engage, frontline, damage mix, curated pairings, and archive-wide GRID evidence. The final rank adds the current-game draft swing and Fearless pool adjustment. The [coaching instructions](../COACHING.md) explain what the assistant looks for. [GRID schema](https://github.com/cloud9esports/stl-hackathon-2026-grid-starter) · [GRID license](https://github.com/cloud9esports/stl-hackathon-2026-grid-starter/blob/main/LICENSE.md)

## Host with Docker

The image bundles the app, the imported database and the scouting files built from it. Raw GRID files stay out of the image. Build it from a checkout whose `.draft-room` folder holds a current import (see **Import GRID history** and the build commands above). `.dockerignore` lists exactly which data files are sent.

```powershell
docker build -t ledar .
docker run -d --name ledar -p 7860:7860 --env-file ledar.env ledar
```

Keep the settings in an env file outside the repository, such as `ledar.env`:

```
LEDAR_PUBLIC_ORIGIN=http://localhost:7860
LEDAR_ACCOUNTS={"coach": "<password>", "judge-demo": "<password>"}
```

On Windows, `.\run-container.ps1` does this with `ledar.env`. It builds the image when missing, replaces any running `ledar` container, waits for startup and prints the address. Add `-Build` after code or data changes, `-Port 8792` for another port, or `-Stop` to remove the container.

To add or reset an account in a running container, run `docker exec -it ledar python -m draft_room.web.accounts set-password <name>`. Without a volume on `/app/state`, that account lasts until the container is removed. Accounts in `LEDAR_ACCOUNTS` are recreated at every start.

| Setting | Purpose |
| --- | --- |
| `LEDAR_PUBLIC_ORIGIN` | The address people open, such as `https://ledar.example.com`. Requests for any other host or origin are refused. An `https` address also marks cookies `Secure` and sends HSTS. |
| `LEDAR_TRUST_PROXY=1` | Behind a reverse proxy, read the client address and host from `X-Forwarded-For` and `X-Forwarded-Host`. |
| `LEDAR_FRAME_ANCESTORS` | Origins allowed to embed the app in a frame, such as `https://huggingface.co`. Cookies then use `SameSite=None; Partitioned`. |
| `LEDAR_ACCOUNTS` | JSON object of usernames and passwords, created or reset at every start. There is no public sign-up. |
| `LEDAR_ACCOUNTS_ONLY=1` | Accounts not listed in `LEDAR_ACCOUNTS` can no longer sign in (their series are kept). Removing a name and restarting revokes it. |
| `LEDAR_DEMO_USER`, `LEDAR_DEMO_PASSWORD` | One more account, for single-account setups. |
| `LEDAR_STATE` | Writable folder for accounts and saved series (`/app/state` in the image). Mount a volume there to keep them across restarts. |
| `LEDAR_BACKUP_BUCKET` | Cloud Storage bucket that keeps `series.sqlite3` when the container's disk is wiped, as on Cloud Run. The app restores it at startup, uploads after changes and again on shutdown, and refuses to start if the download fails. Needs one instance and a service account with object access to the bucket. |
| `LEDAR_BACKUP_INTERVAL` | Seconds between uploads after changes (default 30). |
| `LEDAR_DATA` | Folder with the database and built scouting files (`/app/data` in the image). |
| `PORT`, `LEDAR_HOST` | Listening port and address (`7860` and `0.0.0.0` in the image). |

Run a single container. Sign-in has no attempt limit, so nobody can be locked out; password checks are slow on purpose and only four run at once.

### Hugging Face Spaces

Sign in with a write token using `hf auth login`, then publish a Docker Space:

```powershell
python -m pip install -U huggingface_hub
python deploy/huggingface_space.py --space <your-name>/DASH
```

The script uploads the Dockerfile, code and built data, and sets the public address, proxy and embedding variables. The image contains data derived from GRID, so the Space is **private** by default and only people you add can open it. `--public` works only together with `--data-permission-confirmed`. Use it only with written permission from the data owners: the starter licence forbids making the data or derivatives of it available to third parties. Add a Space secret named `LEDAR_ACCOUNTS` with the JSON list of accounts, such as one for you and one for judges. Accounts and series reset when a free Space restarts.

## AI connections

The draft board currently operates locally. The following connection instructions apply when the chat interface is enabled.

Open **AI settings** in DASH. To use your own key, paste it in **OpenAI API key**, optionally enter a model ID, and click **Use API key**. The default model is GPT-5 mini. The app checks the key when you send a strategy question and reports API errors alongside the local answer. API usage is billed separately to your OpenAI API project. The key lives in server memory for this browser session and is cleared when you disconnect or restart the app. Enter the key only in the local AI settings field. [OpenAI API keys](https://platform.openai.com/api-keys) · [API billing](https://help.openai.com/en/articles/9039756-managing-billing-for-chatgpt-and-the-api-platform)

The model receives the typed question, manually recorded draft and a locally computed candidate shortlist. Imported GRID rows, team history and match counts stay in the application. The local rules engine validates actions.
