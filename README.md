# LeDAR

**Draft & Analytics Room for League of Legends**

A local League of Legends tournament draft workspace for pre-match rehearsal. Configure the matchup, record picks and bans, and get suggestions based on draft legality, team history, and composition.

LeDAR is an unofficial fan project and is not endorsed by Riot Games. See [Legal](#legal).

## Run in PyCharm

Open this folder and select a Python 3.11+ interpreter. In the PyCharm terminal:

```powershell
python -m pip install -r requirements.txt
python app.py
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765). Keep the Python process running. Use `python app.py --port 8766` for a port conflict. Use the printed address to open the app.

LeDAR can score both teams concurrently when projected draft outcomes affect both rankings. Use `python app.py --analysis-workers 1` to score serially.

The app fetches Riot's Data Dragon catalog and uses Riot's CDN for champion icons. If Riot is unreachable, it uses its on-device cache or an offline roster with initials.

There is no public sign-up. To create or reset accounts, list them as JSON before starting the app. Each password needs 8 to 128 characters. Listed accounts are created, or their passwords reset, at every start. Others are kept.

```powershell
$env:LEDAR_ACCOUNTS = '{"coach": "<password>", "judge-demo": "<password>"}'
python app.py
```

You can also add or reset one account from a terminal with `python -m draft_room.web.accounts set-password coach`, which asks for the password. `python -m draft_room.web.accounts list` lists usernames.

LeDAR scouts from GRID match data only. Until the data is built, match settings explain how to import it and no series can start.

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

## Project structure

- `draft_room/domain/` defines the champion catalog and draft rules.
- `draft_room/analysis/` scores draft options and explains recommendations.
- `draft_room/grid/` imports GRID data and builds scouting and model artifacts.
- `draft_room/backtests/` replays historical drafts and evaluates ranking policies.
- `draft_room/web/` serves the app and handles account connections. `web/` contains the browser modules and assets.
- `tests/` covers draft workflows, scouting, and account connections.

## Rehearse a draft

Accounts and series are stored on this machine in `.draft-room/series.sqlite3`, or in the folder named by `LEDAR_STATE`. The same signed-in account can open them from another browser connected to this app instance.

1. Sign in with your provisioned local account. From **My series**, choose **New series** to open match settings, then choose **Start series**. Each draft action is saved automatically. Use **Continue** in the library to resume. The sidebar lists the games and opens completed drafts for review.
2. In **Match settings**, set both teams, your Game 1 map side, first draft pick, and best-of format. Select your event's **Tournament patch** before the first ban. LCS presets cover 26.1 through 26.23 and apply the patch roster plus known release-patch restrictions. Add any organizer restrictions under **Event-disabled champions**. The patch applies to the entire series.
3. Click a recommendation on the active team's panel or use the center champion pool to record a pick or ban. **Why?** opens the explanation. Filter the pool by role, composition trait, or availability. **Undo** reverses the last current-game action.
4. Your team is always on the left, with the **Draft assistant** and composition checklist below it. The opponent is on the right, with predictions from the same ranking logic. The center score follows the team order. When the other team acts first, the shortlist assumes its projected moves.
5. After all 20 slots, select **Record result**. Full Fearless carries forward picks made by both teams. Ordinary bans expire. With **LCS 2026 · Right of Choice**, the previous loser selects map side or draft position and the previous winner chooses the remaining setting. LeDAR records the two choices in sequence. To start another match, return to **My series** and choose **New series**.

The 6/6/4/4 pro snake sequence follows first draft position independently of map side. The LCS ruleset starts with manual Game 1 settings because Game 1 rights depend on the event stage. The patch presets block Shyvana on her 26.6 rework patch and Locke through his 26.13 release patch. Pick the competitive patch announced for your event. [LCS rulebook §§2.6–2.7](https://static.wikia.nocookie.net/lolesports_gamepedia_en/images/2/22/LCS_2026_Rulebook.pdf/revision/latest?cb=20260113065351#page=12) · [Riot Data Dragon](https://developer.riotgames.com/docs/lol#data-dragon) · [Patch 26.6](https://www.leagueoflegends.com/en-us/news/game-updates/league-of-legends-patch-26-6-notes/) · [Patch 26.13](https://www.leagueoflegends.com/en-us/news/game-updates/league-of-legends-patch-26-13-notes/)

## Multi-turn ranking

### Live draft tools

The center of the board shows each team's plan after its second pick. **Composition** expands the setup, fallback, opposing threat and execution risks. These reads use locked picks. **Branches** lets you inspect a ranked action and switch between continuations searched for it. Highlighted moves differ from the main line. **Compare** shows two choices, their first opposing response and projected plans. During bans it also shows the cost to our pools and possible same-role replacements. Exploration never records a move or changes the ranking mode.

**Player pools** uses the latest observed complete lineup and up to 45 appearances per player across teams. Names and inferred roles come from the GRID response snapshot. Rebuild older snapshots with the command below to populate them. **Available only** filters out unavailable champions, including Fearless locks. The opponent forecast separates the team's sample from GRID-wide slot counts and sequences after the preceding move. These counts are descriptive. Assumed moves appear above future predictions.

**Phase weights + package exploration** is the default. Why? shows the recommended pair and supporting evidence when available. Branches previews the pick sequence. Neither the package nor the four advisory signals adds points by default. Without GRID response data the app falls back to Original. The ranking selector keeps phase weights and the six experiments described below. Saved drafts using retired rankings switch to phase weights and keep their actions. The card shows a possible line by map side and **Why?** shows the signed adjustment. If the opponent acts before the suggested slot, the line assumes the existing projected prefix. Draft Edge still uses its own full-draft projection.

The search removes each candidate from the legal pool, respects prior Fearless locks and checks feasible role assignments. From a ban it continues through remaining bans and the next two pick rotations. From a pick it searches through our reply or the phase boundary. It branches over up to two choices at the first follow-up and pick slots, then favors strong opposing replies. Team history, patch usage, composition gaps, pairings and denial costs are heuristics. A missing continuation contributes zero. Scores are centered within the shortlist and capped at ±0.35 points. The simulated branches carry no calibrated probabilities.

Run the paired comparison and scouting check from the project root.

```powershell
python -m draft_room.backtests.rotation ..\stl-hackathon-2026-grid-starter --workers 8
python -m review.scout_check
```

The January 24–October 13, 2026 replay used saved production weights for both arms and the same 421 drafts. Top-three agreement rose from 19.33% to 19.62% on 4,210 picks and from 9.69% to 9.83% on 4,210 bans. Series-bootstrap 95% intervals for the changes were −0.10 to +0.67 and −0.07 to +0.33 percentage points. Top-one fell from 8.88% to 8.76% for picks and 3.56% to 3.42% for bans. This period has been used in prior development. The results are exploratory. See `.draft-room/rotation-backtest.json` for phase results and ranking gaps.

## Historical opponent responses

**Hybrid** uses draft history and the latest observed player pools to rank our choices. Picks consider our players' experience and bans consider the opposing lineup's experience. Opponent forecasts and simulated opponent turns use history without individual pools. The split follows the team across selection order and map-side changes.

If GRID is unavailable, or the snapshot is missing or mismatched, the history modes use **Original** on both sides and show a notice. The saved preference remains intact. With history but no recorded lineup for a team, the model can still use sequence evidence.

Run these commands in order from the project root after importing GRID. The first builds the local live snapshot. Restart the app to load it. The other two regenerate all baseline prefixes and compare all six modes.

```powershell
python -m draft_room.grid.responses ..\stl-hackathon-2026-grid-starter
python -m draft_room.backtests.rotation ..\stl-hackathon-2026-grid-starter --workers 8
python -m draft_room.backtests.responses ..\stl-hackathon-2026-grid-starter --workers 8
python -m draft_room.backtests.composition_scout
```

The model counts champions by slot, phase and patch within the latest 160 usable drafts. It also counts the action immediately following the previous champion at that slot across available history. The optional player term uses the strongest individual champion frequency among the last known five, adding 12 games to the denominator and retaining up to 45 appearances per player across transfers. Picks use the acting team, bans the targeted team. Public appearances cannot establish scrim readiness or confirm starters. The coefficients are heuristic. The browser displays a forecast separately from strategic cards because popular actions may be poor fits.

Multi-turn branches use those scores for legal continuations and weight the two opponent replies by relative demand. The root adjustment is centered within the shortlist and capped at ±0.45 in addition to the ±0.35 continuation adjustment. **Why?** separates these contributions. Individual IDs stay out of the served snapshot.

### Full replay results

All 8,420 decisions from 421 games in 182 series were rescored with fixed production weights. The response replay releases a series only after its last day and reconstructs player profiles without the evaluated game's lineup. The response snapshot used in the live app is separate. The top-three figures below show agreement with recorded decisions. Replies count only changes of acting side, covering 2,947 picks and 3,368 bans. The older forecast baselines use recent team frequency and the prior search's branch ordering respectively. The strategic columns compare the actual rankers.

| Mode | Pick replies | Ban replies | Pick recommendations | Ban recommendations |
|---|---:|---:|---:|---:|
| Original | 10.79% | 15.65% | 19.33% | 9.69% |
| Multi-turn | 15.41% | 15.68% | 19.62% | 9.83% |
| Draft history | 28.84% | 33.05% | 25.68% | 17.20% |
| Draft history and player pools | 28.30% | 31.80% | 26.18% | 17.39% |
| Hybrid | 28.84% | 33.05% | 26.22% | 17.51% |
| Hybrid + composition and execution | 28.84% | 33.05% | 25.94% | 17.46% |

Adding player pools to history changed reply accuracy by −0.54 points for picks and −1.25 for bans. Series-bootstrap 95% intervals were −1.43 to +0.27 and −2.20 to −0.34 points. Its incremental recommendation changes were +0.50 and +0.19 points, both intervals crossing zero. Replacing only the continuation search without the root adjustment reached 19.52% for picks and 9.60% for bans. Most of the agreement improvement came from reranking the current action.

The full report in `.draft-room/composition-backtest.json` includes top-one, top-three, reciprocal rank, phase breakdowns, close-game ranking gaps and paired intervals. The top-level groups are ranking for strategic cards, forecast for every slot, and replies for opposing turns. The history key includes individual pools and sequence omits them. This evaluation period has been used previously. No win-rate benefit is established.

### Contextual ranking and experimental ban impact

The historical Stage 1 baseline adds contextual evidence to Hybrid at the current slot and during rotation search. It uses the last 160 released drafts, rewarding same-team examples, overlapping allied and opposing picks, the previous two actions at the root and recent observations. Role availability averages feasible assignments weighted by the role model. Earlier bans in the current series follow the acting team across side changes. Player pools retain Hybrid's actor-side restriction. Rebuild the GRID response snapshot after updating to include team and sequence context. An older snapshot still supports the existing Hybrid features.

Stages 1 + 2 adds a bounded ban adjustment after search. It evaluates leaving a threat available versus removing it, pairing each opposing pick with an available allied answer. It scans all feasible picks per side, considers the top three alternatives plus the best feasible same-role replacement, and discounts lower-demand threats. Losing access to our own priority or comfort pick costs more when we have pick priority. The paired scenarios hold current locks fixed and score one pick apiece. The normal rotation search handles intervening bans. The Why? panel reports the paired scenario when supported. The gap is a heuristic, with no causal interpretation.

To reproduce from the same database and original rotation prefixes, run

```powershell
python -m draft_room.grid.responses ..\stl-hackathon-2026-grid-starter
python -m draft_room.backtests.contextual ..\stl-hackathon-2026-grid-starter --workers 10
python -m draft_room.backtests.context_report
```

The replay saves per-decision ranks to `.draft-room/context-rows.json` and the report to `.draft-room/context-backtest.json`. It uses earlier completed series for the historical snapshot and aligns previous games' map sides to the team under evaluation. The original 12 candidates remain fixed. The extended coverage diagnostic appends up to eight unique context forecasts without reranking. Log loss and top-one calibration error use a fixed softmax scale of three with 2% uniform mass across legal champions. The UI does not show those as probabilities. Paired intervals resample whole series 2,000 times.

#### Corrected contextual replay results

The full replay covers 8,420 decisions in 421 games from 182 series. All Original and Hybrid top-one, top-three and reciprocal-rank baselines matched the previous composition replay. Each percentage below measures how often the recorded action appeared in the top three. The Original reply baseline uses recent team frequency. Reply metrics only include changes of acting side.

| Metric | Original | Hybrid | Context | Context + ban impact |
|---|---:|---:|---:|---:|
| Pick recommendations | 19.33% | 26.22% | 27.08% | 27.08% |
| Ban recommendations | 9.69% | 17.51% | 19.05% | 18.81% |
| First bans | 8.87% | 20.39% | 21.58% | 21.38% |
| Second bans | 10.93% | 13.18% | 15.26% | 14.96% |
| Pick replies | 10.79% | 28.84% | 33.36% | 33.36% |
| Ban replies | 15.65% | 33.05% | 37.14% | 37.14% |
| Second ban replies | 10.77% | 22.64% | 26.37% | 26.37% |

Of 1,684 second-phase bans, Context matched 257, Hybrid 222 and the combined model 252. Relative to Hybrid, Context gained 2.08 percentage points (paired 95% interval +1.27 to +2.90) and the combined model gained 1.78 (+0.98 to +2.61). Ban impact alone added eight matches and lost thirteen compared with Context (−0.30 points, interval −0.88 to +0.24). Context beat Hybrid in all three chronological thirds of this previously used evaluation period. These results measure recorded choices and do not establish a win-rate improvement.

Second-phase shortlist coverage rose from 31.12% to 70.25% in the hypothetical 20-candidate union. This is a candidate retrieval diagnostic only. The contextual forecast improved log loss, but top-one calibration error increased on second-ban replies from 0.007 to 0.078 under the fixed score conversion. Keep the forecasts ordinal. Ban impact remains available for historical replay.

### Expanded shortlist ranking

The **Stage 1 + expanded shortlist** baseline retains the original 12 candidates and appends up to eight other champions from the top 20 contextual forecasts in forecast order. Only candidates that passed the live strategic and role eligibility rules qualify. The search uses the projected prefix if other actions must happen first. Both teams use the history-only forecast for retrieval. Stage 1 keeps its normal player evidence when scoring our options.

**Expanded shortlist + reranking** gives feasible candidates a bonus that tapers from 0.85 points at forecast rank 1 to zero outside the top 20. The bonus is proportional to log(21 / rank), with a fixed scale chosen before replay. Why? identifies the forecast rank and additions. The expansion-only mode remains available. The replay includes a separate reranking control with the original 12 candidates.

```powershell
python -m draft_room.backtests.rotation ..\stl-hackathon-2026-grid-starter --expanded --workers 9
python -m draft_room.backtests.expanded ..\stl-hackathon-2026-grid-starter --workers 9
python -m draft_room.backtests.expanded_report
```

The first command rebuilds eligible candidates and their base scores using historical scouting. The second replays the same decisions under each mode. The last writes `.draft-room/expanded-backtest.json` with top-one, top-three, reciprocal rank within three, shortlist coverage, paired intervals and chronological splits. Winner-minus-loser gaps use a common top-12 scale, so ranks beyond 12 receive zero credit.

#### Expanded replay results

The same 8,420 decisions from 421 games and 182 series reproduced every recorded action rank from the Original, Hybrid and Stage 1 runs. Top-three agreement with the recorded decisions was:

| Decision | Original | Hybrid | Stage 1 | Rerank 12 only | Expand only | Expand and rerank |
|---|---:|---:|---:|---:|---:|---:|
| Bans | 9.69% | 17.51% | 19.05% | 22.07% | 23.44% | 32.68% |
| Picks | 19.33% | 26.22% | 27.08% | 27.96% | 30.59% | 34.82% |
| First bans | 8.87% | 20.39% | 21.58% | 24.15% | 27.79% | 39.75% |
| First picks | 15.36% | 23.48% | 24.31% | 25.34% | 29.69% | 36.58% |
| Second bans | 10.93% | 13.18% | 15.26% | 18.94% | 16.92% | 22.09% |
| Second picks | 25.30% | 30.34% | 31.24% | 31.89% | 31.95% | 32.19% |

The second-ban shortlist included 1,186 recorded choices out of 1,684 (70.43%), up from 524 (31.12%). With both changes, 372 reached the top three, including 100 newly retrieved champions. Relative to Stage 1, 157 decisions gained a match and 42 lost one. The gain was 6.83 percentage points (paired 95% interval +5.21 to +8.43). Adding retrieval to reranking alone gained 3.15 points (+1.76 to +4.56). Against Stage 1, the combined mode improved in all three chronological thirds.

Forecast rank is a strong signal for reproducing historical choices. This period has been used in earlier evaluations. The close-game winner-minus-loser gaps decreased overall for picks and bans compared with Stage 1, so the replay does not establish better match outcomes.

### Phase weights and pick packages

The Pick packages experiment applies the package bonus to phase-weighted recommendations. The default uses that search for exploration only. Why? explains the scoring multipliers, and Branches shows the package preview when another allied pick remains in this phase.

Every phase now uses plain multipliers (1 for forecast, demand and continuation). Earlier multipliers were tuned only for agreement with recorded drafts:

| Phase | Forecast | Demand | Continuation |
|---|---:|---:|---:|
| First bans | 2.5 | 1.5 | 1 |
| First picks | 1.5 | 1.5 | 1.5 |
| Second bans | 3 | 1.5 | 1 |
| Second picks | 1 | 1 | 1 |

For each phase, a 72-point grid search maximized top-three agreement plus 0.35 times reciprocal rank within three, penalized by 0.001 times squared distance from unit multipliers. Validation used 108 series and 6,180 decisions starting 2025-08-10. They let league-wide draft habits outweigh team, player and matchup evidence: in a 40-turn audit, draft history made up a median 64% of each top card's score. They are kept as `AGREEMENT_WEIGHTS` in `draft_room/analysis/phase_weights.py`.

### Team habits in the forecast

The forecast adds each team's own recent drafts to the league-wide counts. For a pick it uses the acting team's picks in that phase. For a ban it weighs the banning team's own bans in that phase and the other team's picks, half each. The last 40 drafts count, with a half-life of eight drafts, and a team with n drafts on record gets n / (n + 6) of the full habit term. The response snapshot (`grid-responses.json`, version 2) stores these habits; rebuild it with `python -m draft_room.grid.responses <grid_root>`.

`python -m draft_room.backtests.team_forecast <grid_root> [--validation]` replays every saved decision chronologically and compares the forecast and the final ranking before and after. Against the earlier league-only forecast with agreement weights, team habits with plain weights:

| Window | Decisions | Top-three agreement | Wins gap (95% interval) | Ban forecast top three |
|---|---:|---:|---:|---:|
| Validation | 6,180 | −2.1 points | −0.010 to +0.008 | 43.7% vs 42.4% |
| Holdout | 8,420 | −2.2 points | +0.001 to +0.018 | 37.1% vs 36.4% |

The change gives up about two points of agreement with what pro teams did, for an equal or slightly better winner-minus-loser gap. Replacing league counts with team habits, trusting all 40 drafts equally, halving the forecast weights, or forecasting bans only from the other team's picks each did worse on agreement or on the validation wins test. In the same audit, draft history's median share of a top card's score fell to 53%.

Package search considers the next allied pick in the same phase. It checks up to eight feasible partners per first pick using draft history in both orders, pairing evidence and composition fit. On consecutive picks it compares the two orders when both appear in search. Across an opponent turn, it considers partners available after the simulated reply and counts how often the first champion disappears in other simulated lines. It refreshes downstream moves after changing partners. The adjustment is capped at ±0.32 points. Opponent responses can invalidate a planned partner. The board recalculates after each actual move.

To reproduce, build the expanded holdout prefixes above, run the validation commands, verify the selected multipliers against the frozen table and run the holdout replay and report.

```powershell
python -m draft_room.backtests.rotation ..\stl-hackathon-2026-grid-starter --validation --workers 8
python -m draft_room.backtests.phase_validation ..\stl-hackathon-2026-grid-starter --workers 8
python -m draft_room.backtests.tune_phases
python -m draft_room.backtests.phase_features ..\stl-hackathon-2026-grid-starter --workers 8
python -m draft_room.backtests.phase_report
```

The summary in `.draft-room/phase-package-backtest.json` separates individual actions and two-champion recommendations. All four baseline ranks matched the prior replay on every decision in 421 games across 182 series.

| Top-three agreement | Expanded | Phase weights | Packages | Both |
|---|---:|---:|---:|---:|
| Bans | 32.68% | 36.01% | 32.68% | 36.01% |
| Picks | 34.82% | 35.80% | 34.77% | 35.75% |
| Second bans | 22.09% | 25.53% | 22.09% | 25.53% |
| Adjacent picks in order | 7.60% | 7.76% | 10.06% | 10.21% |
| Picks across replies in order | 3.88% | 3.96% | 4.59% | 4.67% |

Ordered agreement counts the exact first and next allied champion in any of the first three suggested lines. Unordered agreement also accepts the reverse. The evaluator looks up the second champion only after generating the features. The gains were clearest for consecutive picks. The change across replies had a paired 95% interval of −0.15 to +1.70 percentage points versus expanded. Historical agreement cannot establish better match outcomes. The close-game ranking gap for bans decreased from 0.0204 to 0.0129 with phase weights. This comparison period has been used in earlier experiments.

### Response risk, late picks, player proficiency and Fearless resources

Why? separates strategic considerations from the score breakdown. It shows available evidence for response risk, late-pick matchups, player proficiency and flexibility, and Fearless pool depth. Settings → Draft ranking lets you score one of these signals, all four together, or pick packages. Each experiment starts from phase weights. Only the selected factors move into the score breakdown.

Why? also shows five read-only assessments when the phase-weighted search has enough evidence. These stay advisory in every scoring experiment.

- **Ban or leave open** compares the next pick on each side, including a possible pivot to another role. It skips intervening bans and assumes the opponent takes the threat if available.
- **Player pool pressure** counts observed champions still feasible for the inferred opponent role. It excludes unavailable picks, including previous Fearless locks. The player may have unobserved options.
- **Historical draft patterns** uses up to 160 released drafts. It reports same-slot observations for our team, the exact preceding two actions, or at least two matching picks on corresponding sides. Samples can overlap and include games where the champion was unavailable. Earlier series bans follow our team across side swaps.
- **Composition after this pick** compares champion capabilities, the game plan and execution difficulty immediately before and after the pick. The separate projected line includes simulated continuations.
- **Role flexibility** counts feasible assignments and identifies earlier picks whose remaining roles narrow. A new flex can preserve the total count while ruling out an earlier assignment.

Run `python -m draft_room.backtests.advisory ..\stl-hackathon-2026-grid-starter --workers 8` to compare ordered candidate IDs and scores with these five reads disabled and enabled. The four existing signals and package exploration stay enabled on both sides. The replay writes `.draft-room/advisory-backtest.json`.

- Response risk compares demand-weighted expected utility with the worst evaluated reply. The bounded tree uses up to two replies per pick and first counter-ban, includes composition at the horizon and chooses allied responses with a 65/35 expected-to-worst blend. Only the residual versus the previous rotation estimate affects rank. Branches labels the adverse line. Utility is a heuristic, and the search can miss stronger moves.
- Late picks evaluate Top, Mid and Bot using at least three prior matchup observations and shrink lane-gold differences toward zero. A revealed opponent must hold that role in all feasible assignments. Otherwise, a possible adverse response reduces blind-pick value. The penalty increases if another allied pick after an opposing turn can preserve the counterpick.
- Player proficiency estimates role assignments from the latest complete historical lineup. It uses up to 45 appearances per player across teams, emphasizes the last 12, and shrinks champion performance toward the player's own record. Multiple feasible players with at least two appearances provide flex evidence. It cannot measure scrim performance or isolate player skill from team strength.
- Fearless resources estimates how removing a champion affects each side's observed backups at the inferred role. It compares subsequent options through the expected remaining games, assuming evenly matched teams. Current bans expire. Picks remove options from both teams. The score is inactive in standard drafts and when no future games remain.

Rebuild the response snapshot and run the full replay from the expanded holdout prefixes with

```powershell
python -m draft_room.grid.responses ..\stl-hackathon-2026-grid-starter
python -m draft_room.backtests.strategy_features ..\stl-hackathon-2026-grid-starter --workers 8
python -m draft_room.backtests.strategy_report
```

The report in `.draft-room/strategy-layers-backtest.json` covers 8,420 decisions in 421 games and 182 series. Player histories and lane samples use only earlier completed series. Every previous rank matched the prior seven-mode replay. These percentages measure top-three agreement with recorded decisions.

| Phase-weighted mode | All picks | All bans | Second bans | Late picks |
|---|---:|---:|---:|---:|
| Default | 35.80% | 36.01% | 25.53% | 32.19% |
| Response risk | 35.68% | 36.08% | 25.71% | 31.95% |
| Late-pick safety | 35.82% | 36.01% | 25.53% | 32.24% |
| Player proficiency | 35.56% | 35.96% | 25.65% | 32.60% |
| Fearless resources | 35.99% | 36.01% | 25.53% | 32.42% |
| All four | 35.56% | 35.96% | 25.59% | 32.30% |

Keeping phase ranks fixed and optimizing only the preview increased consecutive ordered pairs from 98 to 127 of 1,263 (+2.30 points, paired 95% interval +1.16 to +3.49). Across opposing replies, exact pairs increased from 50 to 57 of 1,263 (−0.32 to +1.37 points for the change). The four new ranking signals together changed pick agreement by −0.24 points and ban agreement by −0.05 points. Both paired intervals included zero. This repeated evaluation period provides no evidence of a win-rate benefit.

### Composition and execution

Why? includes advisory composition and execution reads. The historical Hybrid + composition and execution experiment also scores the plan when choosing allied continuations and ordering our shortlist. Opponent forecasts, legal choices, Draft Edge and the GRID fallback stay unchanged. The displayed continuation is one example. The adjustment averages over simulated replies and can differ from the example.

At the end of each search line the evaluator compares both sides. It checks for distinct initiators and follow-up, carry protection against dive, siege, side pressure with mid clear, damage into frontlines, conflicting farm needs and champions asked to both engage and peel. The three largest strengths and risks on each side contribute to the difference. The smaller team's pick count sets its multiplier (0, 0.10, 0.22, 0.45, 0.75 or 1). Allied branches add 0.4 times the difference to continuation utility for selection. The final adjustment uses 0.14 times the difference relative to the shortlist mean, capped at ±0.18 points. These are hand-set kit heuristics. Builds, actual player mechanics and practice history are unknown.

After lock the scout names the primary plan, champions responsible, the opponent's likely plan, a counter and a fallback. Execution risk reflects the number of coordination checks, including the extra timing dependency for dives and side pressure. Lower means zero flagged checks, moderate means one and high means at least two. These estimates are separate from measured lane and pathing tendencies.

On the 421-game replay, the new ranker gained 25 recorded top-three picks and lost 37 versus Hybrid. Bans gained two and lost four. The paired 95% intervals for the changes were −0.61 to +0.05 percentage points for picks and −0.17 to +0.05 for bans. Late picks fell from 30.34% to 29.45% (−1.66 to −0.06 points). The close-game winner-minus-loser ranking gaps showed no clear improvement. Composition scoring remains optional.

The separate macro archive yielded 844 plans across 422 games. The kit score favored the winner in 190 of 385 non-tied games (49.35%, series-bootstrap interval 44.74%–54.19%). This unadjusted diagnostic checks score direction, not whether following a plan would change an outcome. See `.draft-room/composition-scout.json`.

## Draft edge and option swings

For two teams in the local GRID model, the board's 100-point draft edge shows the estimated advantage from picks and bans with team, roster and side strength set equal. It combines composition, known pairings, team familiarity and target bans with observed champion and patch performance and player–champion familiarity. The model learns each factor's weight from earlier GRID game outcomes. Demo and unsupported matchups use the original composition and scouting heuristic.

**Win outlook** shows a separate forecast for the actual matchup. Its first row uses team Elo, a rating based on the five players' past team results, and map side. The second adds the learned draft factors. The app assumes each team's latest complete lineup in the archive and uses the latest imported patch for patch-form features. The player rating measures results with prior lineups and has no individual performance data.

Before the board is full, the app projects both teams' remaining moves using its local draft heuristic. It weights the greedy completion at 60% and two near-best continuations at 20% each. The assistant compares up to 12 shortlisted candidates and pins the three highest ranked options. Each preview forces a different action and recalculates the projection. Its swing compares the resulting score with the current projection. If the opponent acts first, the previews assume the projected opponent moves before the next allied slot. Once drafting ends, the score uses the recorded picks and bans.

Open **Why?** on any suggestion to see its current-game Draft Edge swing, the signed GRID and Fearless adjustments, and the shortlist signals. Each card shows the champion's team and GRID-wide win rates with sample sizes when available. Early picks lead with those records, and flex reasons appear last. The GRID ranking applies separate ban and pick weights. The early pick round adds a bounded adjustment for champion win records and contested picks. The final pick round adds role-filtered matchup evidence against already recorded opponent picks. These slot adjustments have their own held-out replay below. Cards also show recent team usage, specific matchups and tradeoffs when available. Routine open-role fit stays in **Why?**. **Why?** shows those contributions and any evidence with zero ranking weight. Draft Edge and Win outlook use the previously backtested model. The recommendation replay below tests the rank against observed drafts.

GRID scouting compares the champion's archive-wide record with the relevant team's record and team baseline. All rates show wins and sample sizes. It compares allied pair results, looks for opponent pairs a ban can disrupt, and displays how often an available partner was drafted with and without the targeted champion. These are historical associations across several patches and leagues. For opposing picks it uses game outcomes against one another and, where supported, same-role earned-gold differences near minute 15. Gold is read within 20 seconds of minute 15. Top, Mid and Bot roles are inferred only when a champion has the same role in every valid assignment of its recorded lineup. Matchups with fewer than five observed gold samples carry zero lane weight. Gold also reflects ganks and team play.

Picked champions highlight their projected lane and show credible flex lanes in muted text. LeDAR reruns one-champion-per-role assignments after each pick or undo. A lock means the remaining credible assignments agree. GRID lane preferences use inferred player roles with team and patch evidence when available. The top three picks rank on their usual-lane assignments. If existing picks cannot fill distinct roles, the app prioritizes legal picks that improve coverage and flags the unresolved roles. Credible flex notes appear as context on those cards and in **Why?**. A distinct situational flex can appear on the optional fourth card.

Choose a plan under **Composition preferences**, below Games, to draft toward one team plan for the current game: Protect the carry, Coordinated dive, Siege and zone, Side-lane pressure, Front to back, or Catch and convert. Each plan lists the pieces the composition read looks for. A pick that fills an open core piece gains 1.0 rank point, a supporting piece 0.5, and each further piece 0.25, up to 1.25. The best candidate for each open piece joins the scored shortlist. The cards always include the best plan pick and the engine's best pick without the plan. The panel ticks off the pieces as they are drafted, and the setting resets when the game's result is recorded. On replayed drafts with a plan set, the top card builds it in 74–100% of pick decisions, depending on the plan. Bans lean the same way: each plan lists the champions that break it, such as divers, assassins and hard engage against Protect the carry, or peel against Coordinated dive. A ban that removes one gains 0.6 rank points, 0.75 when it covers two, and the cards still include the engine's own best ban. On replayed ban decisions the top card removes a threat in 53–97% of cases, depending on the plan. The menu labels Siege and zone as the poke plan.

Set **Planned pick to protect** in Match settings to give supported counter bans a ranking bonus. The ranker can also surface threats to locked lanes, bans that shrink a repeatedly played opponent role pool, and picks that open a flex away from a revealed counter. Composition evidence recognizes poke, dive, peel, protecting a hypercarry, and side-lane pressure. These are champion-kit heuristics.

Build the local lane and jungle proximity evidence after importing GRID.

```powershell
python -m draft_room.grid.lane_scouting ..\stl-hackathon-2026-grid-starter --sample-series 60
```

The builder resolves roles from historical rosters and samples positions between minutes 4 and 9. Low jungle proximity means the allied jungler was within 2,000 map units in at most 20% of the usable snapshots. The app shows early gold in those samples. The statistic measures proximity and gold, with contributions from roamers, lane swaps, and enemy pressure still possible. The pick ranking keeps the low-jungle-attention adjustment. Flexible roles and other strategy signals appear as context in **Why?**. Bans use the earlier tuned ban policy and duo-denial weights. Restart LeDAR to load the generated local evidence.

Under Full Fearless, picking a champion makes it unavailable to both teams in every later game of the current series. The strategy compares the projected future availability of champions for each option with their recorded pick usage on both teams and configured allied comfort. The adjustment weights the remaining games by how many are expected to be played under even game odds. An ordinary in-game ban still expires. Later game outcomes and full future drafts are outside this estimate. Each card sums this up in one **Fearless effect** line after the win rate, such as "Later games: denies Azir, keeps Jinx open for us". **Why?** lists the projection for each champion.

For picks, **Later pick effect** names opponent champions that appear in the projected drafts after this slot and that the candidate clearly counters in its lane. Counter strength runs from 0 to 1. Head-to-head records need at least eight games and start counting at a z-score of 1.5, reaching full strength at 3. Lane gold needs at least five games and counts from a shrunk lead of +150 gold near 15 minutes, reaching full strength at +350. When both sources are clear they must agree. Each champion contributes its pick chance × strength, and the total is capped at 1.

The historical tuning results below predate the fold correction. The later-pick and outcome-ranking replays now freeze role and strength evidence separately before each evaluation period, excluding same-day series. Later-pick outcome features infer lanes from the prefix plus the current pick, using role counts released from earlier series only.

The later-pick value is wired into the pick rank with a validated weight, which is currently 0. The replay below selected 0.5 for denial alone on 3,110 validation picks, a +0.10-point change in top-three agreement. On 4,210 holdout picks that weight changed 231 ranks and moved top-three agreement from 17.91% to 17.81% (95% interval −0.36 to +0.18 points). Larger weights lowered agreement on both periods. Subtracting clear counters of the candidate selected a weight of 0. The card line remains for context. These tests measure agreement with recorded pro picks, not the effect of following the advice.

```powershell
python -m draft_room.backtests.later_picks ..\stl-hackathon-2026-grid-starter
```

A second test checks game results. For each recorded game it sums the denial value of each team's actual picks from past-only scouting. It then adds the difference to the winner forecast trained on the first 60% of series and validated on the next 15%. On 412 holdout games, the strength-and-draft forecast scored a Brier score of 0.22781. With denial added it scored 0.22793, which is slightly worse (95% interval for the gain −0.00021 to −0.00005). The team with more denial value won 47.5% of the 183 games where the values differed (39.4% to 55.2%). The test repeats this for evenly matched teams, using the strength-only forecast. Between 40% and 60% (252 games), denial again made the forecast slightly worse, and the learned draft features gave no measurable gain over strength alone (−0.00173 to +0.00138). Between 45% and 55% (134 games), the team with more denial value won 57.4% of 68 games (43.8% to 69.6%), which is too few games to separate from chance.

```powershell
python -m draft_room.backtests.later_pick_outcomes ..\stl-hackathon-2026-grid-starter
```

### Agreement and game results together

This replay scores the whole final rank two ways on every recorded pick and ban in the validation and holdout series. **Agreement** is top-three agreement and reciprocal rank within the top three. The **win gap** compares the recorded actions of each game's winner and loser. It takes each team's mean shortlist percentile of its recorded actions, where the top card is 1 and an action outside the shortlist is 0, and subtracts the loser's from the winner's. The close-game gap uses games where the pre-draft strength forecast (team, roster and side) is between 40% and 60%. For each action type, a coordinate search tunes the final-rank weights on validation for agreement, for the win gap, and for both scaled by their bootstrap spread. Each result is compared with the live weights on the holdout. Shortlist membership stays as in the live ranking, and the offline re-rank reproduced the app's order on every decision.

On 4,210 holdout picks, agreement-tuned weights raised top-three agreement from 17.91% to 19.31% (95% interval +0.67 to +2.12 points). These weights halve the open-role fit and Pairings weights and raise the strategy weight to 1.5. The close-game win gap moved from +0.008 to +0.011 (−0.006 to +0.014). Weights tuned for the win gap improved it on validation but not on the holdout, where they lowered top-three agreement by 1.66 points. The combined weights changed holdout agreement by +0.62 points and the close-game gap by +0.005, and both intervals included zero. No ban weights changed either measure on the holdout. Between evenly matched teams, the ranking does not yet rate winners' drafts measurably above losers'. The 412 holdout games limit the size of effect this test can detect.

LeDAR uses the agreement-tuned pick weights for the final pick rank. The live ban weights are unchanged. `--save-weights` saves the agreement-tuned weights for an action type only if the validation interval for top-three agreement is above zero and the interval for the close-game win gap reaches zero or higher. The weights go in the ignored `.draft-room/grid-final-rank-weights.json`, tied to the imported database. They change only the order within the shortlist, as in the replay. Restart LeDAR after saving.

```powershell
python -m draft_room.backtests.outcome_ranking ..\stl-hackathon-2026-grid-starter --save-weights
```

Build the scouting summaries and retrain the win model with the authorized GRID checkout that matches the local import.

```powershell
python -m draft_room.grid.scouting ..\stl-hackathon-2026-grid-starter
python -m draft_room.grid.evaluate ..\stl-hackathon-2026-grid-starter --save-model
```

Restart the app to load both summaries. The ignored `.draft-room` output is tied to the exact imported database. Rebuild it after a fresh import.

The backtest selects regularization on a middle validation period, then scores the latest quarter of series. It uses the recorded starting players and completed drafts. Prior outcomes and champion histories come only from series whose last recorded game was on an earlier day. It scores forecasts with Brier score and log loss (lower is better), measures accuracy at 50%, and resamples whole series for paired uncertainty intervals.

On the current import, the 414 held-out games across 182 series yielded a Brier score of 0.2290 for team and side, 0.2279 when adding roster strength, and 0.2274 when adding the learned draft. The draft improvement of 0.0005 had a 95% interval of −0.0006 to +0.0017. The app marks the draft benefit as uncertain. This backtest covers completed drafts, while the board's early-draft projections and suggested counterfactuals remain untested against observed outcomes.

## Game plan after both teams lock

The **Game plan** panel stays at the top of the board. Until both teams lock five picks, it shows how many picks are in. Once the draft locks, the panel highlights and its **Open game plan** button blinks until you open it. The dialog groups the plan into six tabs.

- **Our comp plan** covers the lane to play around, the lane to protect, our jungler's usual route on this champion, whether our support can roam with this bot carry, and the composition plan.
- **Early game** follows first blood, first clear and gank, first reset, and first objective in that order. Both teams show counts and median timings where available, with context on how often first blood happens before 2:00.
- **Counter their comp** covers the opposing jungler's observed visit timings, first-lane estimates, start side, invade rate and scuttle side, their support's roaming, their strongest lane, and how to play into their composition.
- **Lane matchups** covers Top, Mid/jungle and Bot duo. Each lane looks for GRID games with the same matchup. It prefers games where the junglers (top), the full duos (bot) or the mid/jungle pairs (mid) also match. The card reports gold at 10:00 and 15:00, early lane kills, dives under the outer turret, jungle visits and first turret, and flags rates that stand out from the league. With fewer than three direct games, it compares each champion's usual lane result instead.
- **Vision & objectives** shows Control Wards and vision score by 15:00 in each team's last 12 games with telemetry, compared with the league, plus first dragon, void grubs, Rift Herald and first-turret habits.
- **Reference games** shows comparable drafts with the exact five champions or same-archetype swaps.

The banner leads with the lane read from measured GRID evidence, with up to three short calls below it. Without enough lane evidence it shows the composition read and labels it a rule of thumb, since that read picked the winner in only about half of 2026 games. Cards with a measured sample carry a chip marked weak under 8 games, moderate from 8 through 19 and strong from 20. A lane verdict needs five direct games to drive the plan. The estimate is pulled toward each champion's usual lane result with the weight of eight more games. With three or four direct games, any measured advantage or disadvantage is shown as even. In the committed 2026 replay, verdicts that met these rules had the right sign for 100 of 130 lanes (Top 60/72, Mid 14/18, Bot 26/40). Vision lines that match the league fold into one "nothing unusual" card per team.

Lane gold now gives older games less weight, halving their weight every 240 days for Top and Bot and every 365 days for Mid. Lane, jungle, objective and reference scopes show date ranges and patch counts where available. Lane cards can also show names from the team's latest archived lineup with recorded names.

First dragon, first Void Grub and first Rift Herald use the league rate for the team's map side when side-specific observations are available. Small samples are pulled toward that rate. Each objective card labels its separate sample of up to 12 games on that side. The card also reports the team's share of dragons before 20:00, plates by 14:00 and average Void Grubs per game for the newest archived patch season, with a league grub average from the same season. Early 2025 had two grub waves, so mixing seasons can inflate that comparison.

The first-lane visit forecast separates no detected visit from observed visits after 5:00. It adds 12 games of archive prior to first-lane counts and names a lane only with at least three observations, a 15-point lead over the next lane and an adjusted share at least 20 points above the league share for that lane, because most junglers show mid first. The visit forecast qualified in 3 of 844 plans in the committed 2026 replay. The card shows observed counts and the corresponding league share. In the fixed 422-game scouting replay the adjusted most frequent lane was correct 447/778 times versus 396/778 before and 453/778 for always mid. Only 87 met the call threshold, with 55 correct. Mid-only history excludes jungle gold. Champion-only matches cannot trigger a map focus. Lane-only matches (no matching jungler or support) can, and their scope says what was matched. Objective captures describe results and isolated reference games appear as replay examples.

Jungle and opposing support tendencies use the team's own games on that champion when it has at least three. Otherwise they use all teams on that champion, then the team's recent games on any champion. Only jungle scouting prefers games from the last 365 days within the team-on-champion and all-teams-on-champion samples when at least three are available. Our support card looks for the same bot duo across teams first and falls back to the support champion. Each card names its scope and sample size.

The builder samples player positions every five seconds through 15:00 and ignores players while they are dead. A jungle visit counts when the jungler is in a lane or the river within 2,000 units of an enemy laner who stands between the two outer turrets. A support roam counts between 2:30 and 10:00 when the support is outside bot lane and more than 3,000 units from its bot laner. Control Wards come from purchase events with undone purchases removed. Position tracks measure presence. A cover, a river crossing or a lane swap can register as a visit or a roam. Strict gank detection requires at least two consecutive five-second samples inside a lane within 1,500 units of its enemy laner from 2:00 to 10:00. The jungle cards report the first lane visit and first strict gank separately. A gank median needs three detected first ganks, and a gank-based lane estimate also requires a strict majority. A qualifying gank lane takes precedence over the visit forecast. Ward advice uses the earlier available median.

The reference games look for the exact five champions and drafts with one same-role, same-archetype replacement. When the sample is sparse they can also use drafts with two same-role, same-archetype replacements. Two-swap drafts must keep either the bot duo or the mid/jungle pair. References with a known patch come from the latest archived patch season or the one before it. Each recommendation labels its match counts and shows a match example. Win and loss cards describe historical associations and flag conflicts with direct lane evidence.

The GRID evidence compares what happened in our composition's wins and losses and scouts what worked for the opponent's composition. It uses first dragon, bot-lane kills and jungle kill credit before 12:00, kills near standing enemy outer turrets before 12:00, and top/jungle and bot/support gold around 15:00. Counts use games with telemetry for that metric. The tower signal identifies possible dive situations from player and turret positions. Composition reads are available when similar GRID drafts are scarce.

The v3 archive adds player IDs and names by role, first blood and up to five kills before 6:00, level 2/3/4/6 timings, jungle level 4 and position at 3:15, strict ganks, a full-game objective timeline, turret plates before 14:00 and first resets. Level timings use the running level-up count from player state when available. GRID deltas can carry a count of 1, and missing events can leave individual levels or the jungle level-4 timing unavailable. First resets are observed returns to the player's base from 1:30 onward after leaving it, skipping a return within 45 seconds of death. Sparse position samples and incomplete telemetry limit what each card can show.

**Copy briefing** and **Download** export the plan as plain text. Rebuild the local macro archive after importing GRID or upgrading from v2, then restart LeDAR to load it. Rebuild an existing v3 archive to refresh level and reset observations.

```powershell
python -m draft_room.grid.macro_scouting ..\stl-hackathon-2026-grid-starter --workers 6
```

## Recommendation ranking backtest

```powershell
python -m draft_room.backtests.recommendations ..\stl-hackathon-2026-grid-starter
```

The evaluator reconstructs the recorded first pick, map sides, ban/pick sequence and best-of format from GRID. It holds out the latest quarter of series and samples one game per holdout series and one decision from each of its four draft phases. Each policy has the same observed prefix and candidate pool. Except for the ablated feature, it uses the live shortlist, draft projection and ranking rules. For earlier scouting, it uses only series whose final game was on an earlier UTC day. Team and player ratings and lineups come from the same earlier history. The game patch is available before the draft. The replay uses the champion catalog and the documented Locke release cutoff. Per-event disabled lists and team-specific comfort settings are unavailable.

The ranking benchmark reports top-one and top-three agreement with the recorded action, plus mean reciprocal rank across the shortlist. It compares the previous ranking, the full ranking and ablations of champion records, pairings, head-to-head game results, inferred lane gold and Fearless strategy. Lane and Fearless also have separate eligible-position summaries. These metrics show agreement with pro decisions. A logged game reveals only the outcome of the draft that was actually played.

A second test compares held-out winner probabilities using the original strength-and-draft features and versions that add evidence for the observed picks and bans. The Fearless outcome feature measures how earlier picks changed the pool entering a later game. Forecasts include the team, recorded starting players and side. Regularization is selected before the holdout. The report includes Brier score, log loss, accuracy and paired 95% intervals that resample whole series. Neither test establishes what would have happened if a team had accepted a different recommendation.

On the January 24–October 13, 2026 holdout, the full ranker put the recorded action in its top three on 8.65% of 728 decisions, versus 7.69% for the previous ranker. The change was +0.96 percentage points with a paired 95% interval of −1.24 to +3.16. The full ranker matched more bans and fewer picks. Every individual top-three ablation interval crossed zero. On 412 completed games, adding the new evidence changed Brier score from 0.227806 to 0.227855, with 61.7% winner accuracy both ways.

The aggregate results are written to `.draft-room/recommendation-backtest.json`. An ignored, database-specific replay cache makes subsequent runs faster. `--workers 1` runs the evaluator without worker processes. [Riot's Fearless rollout](https://lolesports.com/en-PH/news/fearless-draft-takes-over-2025) · [Locke release patch](https://www.leagueoflegends.com/en-us/news/game-updates/league-of-legends-patch-26-13-notes/)

### Role-specific duos

GRID duo counts use drafts where the Bot and Support or Mid and Jungle could each be inferred consistently from the five champions. Pick rate uses those role-resolved team drafts as the denominator. Win rate uses the games played with the duo. LeDAR weighs outcomes with the partner relative to each champion's results with other partners, downweights sparse samples, and weighs Bot–Support more heavily than Mid–Jungle.

When a strong duo is available, recommendations can name specific picks in the same phase. A pick that would expose a heavily used partner to second bans carries a timing penalty when a supported backup is missing. An opponent that has already shown one member of a strong duo can make the remaining partner a second-phase ban target. The duo adjustments affect recommendation ranking. Their separate held-out replay is described below.

## Tune the ban and pick rankings

```powershell
python -m draft_room.backtests.tune_ranking ..\stl-hackathon-2026-grid-starter --save-weights
python -m draft_room.backtests.tune_ranking ..\stl-hackathon-2026-grid-starter --audit-weights
```

The tuner chooses a separate profile for bans and picks by reciprocal rank within the top three, using the middle validation period. The profiles are frozen before replaying the final quarter of series. The audit holds the tuned draft and role/priority weights fixed while removing scouting and Fearless signals. All reports and weights stay in the ignored `.draft-room` directory. Restart LeDAR after saving the new weights. Weight files are tied to the local import.

The tuned ranker matched the recorded action in its top three on 11.68% of 728 held-out decisions, up from 8.65%. Pick agreement rose from 9.07% to 13.46% (95% interval for the change +0.27 to +8.79 percentage points). Ban agreement rose from 8.24% to 9.89% (interval −1.65 to +4.67). Role fit and recent GRID pick priorities accounted for most of the improvement. With those kept and the extra scouting and Fearless adjustments removed, agreement was 9.34% for bans and 13.74% for picks. Every interval for the added signals included or touched zero. Both validation-selected profiles are saved, with zero-weight evidence still available for review. The archive observes wins only for drafts that were played.

## Phase and duo backtest

```powershell
python -m draft_room.backtests.phase_duos ..\stl-hackathon-2026-grid-starter
```

This replays all picks and second-phase bans in compatible drafts from the same chronological holdout. Each decision uses the recorded prefix, the existing frozen ban and pick weights, and only scouting from series whose final game was on an earlier UTC day. The observed earlier games of a current series supply its known Fearless locks. Four policies share the legal champion pool and projection. They differ in whether phase-specific and lane-duo adjustments apply to the shortlist and final rank.

The report includes top-one and top-three agreement with the recorded action, mean reciprocal rank within the shortlist, and paired 95% top-three intervals that resample entire series. Early and late picks are reported separately. The duo-denial subgroup includes second-phase bans whose full-policy shortlist carried a positive duo bonus. Agreement measures how closely the ranking matches the recorded pro decisions. The archive observes the winner only for the draft that was played.

On the January 24–October 13, 2026 holdout, 421 games from 182 series yielded 4,210 picks and 1,684 second-phase bans. Adding both adjustments moved pick agreement from 13.90% to 15.18% (paired 95% interval for the change +0.42 to +2.11 percentage points). The gain came from early picks, which went from 9.86% to 12.31%. Late picks changed from 19.95% to 19.48%, with the interval crossing zero. Duo weights alone lifted overall pick agreement to 14.99%. Adding phase weights on top of duo weights raised it by 0.19 percentage points (interval −0.39 to +0.74). Second-phase ban agreement rose from 10.45% to 10.93% with duo weights (interval −0.06 to +0.94). Results are saved to `.draft-room/phase-duo-backtest.json`.

## Draft strategy backtest

```powershell
python -m draft_room.backtests.draft_strategy ..\stl-hackathon-2026-grid-starter
```

The replay compares the live ranking against the earlier phase-and-duo ranker, role inference alone, and the complete strategy. The live ranking uses the same candidate selection, scoring, and optional flex as the app. Each strategy signal is also tested on its own and added back to the other signals. By default, two decisions per phase are sampled from each compatible game in the final quarter of series. Role and jungle-proximity data come from before the holdout cutoff. The other scouting features use series completed before each evaluated series. Opponent replies use the recorded draft prefix available at that point. The replay uses the existing historical eligibility rules and has no record of private planned picks or event-specific restrictions.

The report saves top-one, top-three and reciprocal-rank agreement, with paired top-three intervals resampled by series, to `.draft-room/strategy-tuned-backtest.json`. It also compares the tuned policy to the previous policies and counts additional recorded actions covered by the optional flex card. Active-only results restrict each comparison to positions where that signal scored a candidate in a relevant shortlist. The recorded action measures agreement with pro decisions. The archive observes the outcome of the draft that was played.

Add `--audit-flex --slots-per-phase 6` to audit counter-avoidance on every pick in the compatible held-out drafts. The replay uses the usual-lane ranking and the optional fourth flex card. The audit saves under `.draft-room/counter-flex-audit-all-picks.json`.

Use `--audit-ranked-flex` to reproduce the comparison between the retired Draft Edge promotion rule and the usual-lane ranking. The report counts top-three cards with a flex explanation, cards promoted by Draft Edge, and recorded picks gained or displaced. It covers every compatible held-out pick and also reports the original two-picks-per-phase sample in `.draft-room/ranked-flex-backtest.json`.

Use `--audit-restored` to verify the restored usual-lane ranking on the same holdout and measure how often card four adds a recorded pick. The report saves under `.draft-room/restored-ranking-backtest.json`.

Compare wider shortlists with the 12-candidate app default on identical held-out decisions.

```powershell
python -m draft_room.backtests.draft_strategy ..\stl-hackathon-2026-grid-starter --benchmark-shortlists 24 48
```

The report at `.draft-room/shortlist-benchmark.json` includes shortlist recall, top-one and top-three agreement, reciprocal rank, and paired top-three intervals. Shortlist recall measures how often the recorded move reached the final scoring stage.

To measure shortlist width with Draft Edge weighted at 1, run the following comparison. It preserves the remaining tuned weights, samples one decision per phase from one compatible game per held-out series, and writes `.draft-room/shortlist-draft-edge-benchmark.json`.

```powershell
python -m draft_room.backtests.draft_strategy ..\stl-hackathon-2026-grid-starter --benchmark-shortlists 32 64 --benchmark-draft-weight 1 --benchmark-one-game-per-series
```

## AI connections

The draft board currently operates locally. The following connection instructions apply when the chat interface is enabled.

Open **AI settings** in LeDAR. To use your own key, paste it in **OpenAI API key**, optionally enter a model ID, and click **Use API key**. The default model is GPT-5 mini. The app checks the key when you send a strategy question and reports API errors alongside the local answer. API usage is billed separately to your OpenAI API project. The key lives in server memory for this browser session and is cleared when you disconnect or restart the app. Enter the key only in the local AI settings field. [OpenAI API keys](https://platform.openai.com/api-keys) · [API billing](https://help.openai.com/en/articles/9039756-managing-billing-for-chatgpt-and-the-api-platform)

The model receives the typed question, manually recorded draft and a locally computed candidate shortlist. Imported GRID rows, team history and match counts stay in the application. The local rules engine validates actions.

## Import GRID history

LeDAR uses GRID match history only. Use a GRID checkout under a license that permits your use. The hackathon starter license was tied to the event period, including judging. Check your rights before using event data after that period. Keep the checkout outside the project, and keep the generated database in its ignored runtime directory.

```powershell
python -m draft_room.grid.history ..\stl-hackathon-2026-grid-starter --team 'Cloud9 Kia' --team 'FlyQuest' --max-series 40
```

To load every team in the checkout, run the same command with no `--team` filters and `--max-series 0`.

The importer reads the series index and completed, valid game and roster metadata. It also reads Zstandard event feeds for bans when available. Games without a complete ban log still count for pick analysis. Re-importing a series replaces its entries. Restart the app. Pick either team from the region-grouped roster in **Match settings** and save to load their respective scouting histories. Changing teams during an active series asks before clearing the draft and series results. The two teams can be from different leagues or have zero head-to-head games.

Team regions come from the regional competitions listed in GRID metadata. To refresh those regions for an existing import, run `python -m draft_room.grid.history ..\stl-hackathon-2026-grid-starter --team-directory-only`. This preserves the match database and its generated scouting artifacts.

Scouting uses up to 36 recent games per team and prefers the configured map side with at least eight games. The candidate shortlist weighs recent pick frequency, comfort champions, roles, engage, frontline, damage mix, curated pairings, and archive-wide GRID evidence. The final rank adds the current-game draft swing and Fearless pool adjustment. The [coaching instructions](COACHING.md) explain what the assistant looks for. [GRID schema](https://github.com/cloud9esports/stl-hackathon-2026-grid-starter) · [GRID license](https://github.com/cloud9esports/stl-hackathon-2026-grid-starter/blob/main/LICENSE.md)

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
python deploy/huggingface_space.py --space <your-name>/LeDAR
```

The script uploads the Dockerfile, code and built data, and sets the public address, proxy and embedding variables. Add a Space secret named `LEDAR_ACCOUNTS` with the JSON list of accounts, such as one for you and one for judges. Accounts and series reset when a free Space restarts.

## Assets and verification

Team logos are referenced from the [LoL Esports 2025 handbook](https://lolesports.com/en-US/season/113470241010388072/handbook), [2026 handbook](https://lolesports.com/en-US/season/115547545029543948/handbook), and team profiles. The Zeu5 logo is referenced from the [LCS promotion page on PEM.LOL](https://pem.lol/lcs/2027/promotion). Team logos belong to their respective owners. LeDAR shows initials when a logo is unavailable.

Official square champion icons are served from Riot's Data Dragon endpoint. The five role icons in `web/roles` are the Gold position icons from Riot's developer asset pack. The app includes Riot's non-endorsement notice and works independently of the game client. Follow Riot's registration and audit process before public rollout and check asset permission for submission footage. [Riot policies](https://developer.riotgames.com/policies/general) · [Data Dragon](https://developer.riotgames.com/docs/lol#data-dragon) · [Role icon pack](https://static.developer.riotgames.com/docs/lol/ranked-positions.zip)

Run the workflow tests with `python -m unittest -v` and the JavaScript syntax check with `node --check web/app.mjs`. See [HACKATHON.md](HACKATHON.md) for Devpost submission requirements.

## Legal

LeDAR isn't endorsed by Riot Games and doesn't reflect the views or opinions of Riot Games or anyone officially involved in producing or managing Riot Games properties. Riot Games, and all associated properties are trademarks or registered trademarks of Riot Games, Inc.

LeDAR was created under Riot Games' "Legal Jibber Jabber" policy using assets owned by Riot Games. Riot Games does not endorse or sponsor this project.

Team names and logos belong to their respective organizations. Match data comes from GRID and is not included in this repository.
