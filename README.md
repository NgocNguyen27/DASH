# Draft Room

A local League of Legends tournament draft workspace for pre-match rehearsal. Configure the matchup, record picks and bans, and get suggestions based on draft legality, team history, and composition.

## Run in PyCharm

Open this folder and select a Python 3.11+ interpreter. In the PyCharm terminal:

```powershell
python -m pip install -r requirements.txt
python app.py
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765). Keep the Python process running. Use `python app.py --port 8766` for a port conflict. Use the printed IP address for the application and its OAuth callback.

Draft Room can score both teams concurrently when projected draft outcomes affect both rankings. Use `python app.py --analysis-workers 1` to score serially.

The app fetches Riot's Data Dragon catalog and uses Riot's CDN for champion icons. If Riot is unreachable, it uses its on-device cache or an offline roster with initials.

## Project structure

- `draft_room/domain/` defines the champion catalog and draft rules.
- `draft_room/analysis/` scores draft options and explains recommendations.
- `draft_room/grid/` imports GRID data and builds scouting and model artifacts.
- `draft_room/backtests/` replays historical drafts and evaluates ranking policies.
- `draft_room/web/` serves the app and handles account connections. `web/` contains the browser modules and assets.
- `tests/` covers draft workflows, scouting, and account connections.

## Rehearse a draft

1. In **Match settings**, set both teams, your Game 1 map side, first draft pick, and best-of format. Select your event's **Tournament patch** before the first ban. LCS presets cover 26.1 through 26.23 and apply the patch roster plus known release-patch restrictions. Add any organizer restrictions under **Event-disabled champions**. The patch applies to the entire series.
2. Click a recommendation on the active team's panel or use the center champion pool to record a pick or ban. **Why?** opens the explanation. Filter the pool by role, composition trait, or availability. **Undo** reverses the last current-game action.
3. Your team is always on the left, with the **Draft assistant** and composition checklist below it. The opponent is on the right, with predictions from the same ranking logic. The center score follows the team order. When the other team acts first, the shortlist assumes its projected moves.
4. After all 20 slots, select **Record result**. Full Fearless carries forward picks made by both teams. Ordinary bans expire. With **LCS 2026 · Right of Choice**, the previous loser selects map side or draft position and the previous winner chooses the remaining setting. Draft Room records the two choices in sequence. To clear series history, choose **Match settings → New series**.

The 6/6/4/4 pro snake sequence follows first draft position independently of map side. The LCS ruleset starts with manual Game 1 settings because Game 1 rights depend on the event stage. The patch presets block Shyvana on her 26.6 rework patch and Locke through his 26.13 release patch. Pick the competitive patch announced for your event. [LCS rulebook §§2.6–2.7](https://static.wikia.nocookie.net/lolesports_gamepedia_en/images/2/22/LCS_2026_Rulebook.pdf/revision/latest?cb=20260113065351#page=12) · [Riot Data Dragon](https://developer.riotgames.com/docs/lol#data-dragon) · [Patch 26.6](https://www.leagueoflegends.com/en-us/news/game-updates/league-of-legends-patch-26-6-notes/) · [Patch 26.13](https://www.leagueoflegends.com/en-us/news/game-updates/league-of-legends-patch-26-13-notes/)

## Draft edge and option swings

For two teams in the local GRID model, the board's 100-point draft edge shows the estimated advantage from picks and bans with team, roster and side strength set equal. It combines composition, known pairings, team familiarity and target bans with observed champion and patch performance and player–champion familiarity. The model learns each factor's weight from earlier GRID game outcomes. Demo and unsupported matchups use the original composition and scouting heuristic.

**Win outlook** shows a separate forecast for the actual matchup. Its first row uses team Elo, a rating based on the five players' past team results, and map side. The second adds the learned draft factors. The app assumes each team's latest complete lineup in the archive and uses the latest imported patch for patch-form features. The player rating measures results with prior lineups and has no individual performance data.

Before the board is full, the app projects both teams' remaining moves using its local draft heuristic. It weights the greedy completion at 60% and two near-best continuations at 20% each. The assistant compares up to 12 shortlisted candidates and pins the three highest ranked options. Each preview forces a different action and recalculates the projection. Its swing compares the resulting score with the current projection. If the opponent acts first, the previews assume the projected opponent moves before the next allied slot. Once drafting ends, the score uses the recorded picks and bans.

Open **Why?** on any suggestion to see its current-game Draft Edge swing, the signed GRID and Fearless adjustments, and the shortlist signals. Each card shows the champion's team and GRID-wide win rates with sample sizes when available. Early picks lead with those records, and flex reasons appear last. The GRID ranking applies separate ban and pick weights. The early pick round adds a bounded adjustment for champion win records and contested picks. The final pick round adds role-filtered matchup evidence against already recorded opponent picks. These slot adjustments have their own held-out replay below. Cards also show recent team usage, specific matchups and tradeoffs when available. Routine open-role fit stays in **Why?**. **Why?** shows those contributions and any evidence with zero ranking weight. Draft Edge and Win outlook use the previously backtested model. The recommendation replay below tests the rank against observed drafts.

GRID scouting compares the champion's archive-wide record with the relevant team's record and team baseline. All rates show wins and sample sizes. It compares allied pair results, looks for opponent pairs a ban can disrupt, and displays how often an available partner was drafted with and without the targeted champion. These are historical associations across several patches and leagues. For opposing picks it uses game outcomes against one another and, where supported, same-role earned-gold differences near minute 15. Gold is read within 20 seconds of minute 15. Top, Mid and Bot roles are inferred only when a champion has the same role in every valid assignment of its recorded lineup. Matchups with fewer than five observed gold samples carry zero lane weight. Gold also reflects ganks and team play.

Picked champions highlight their projected lane and show credible flex lanes in muted text. Draft Room reruns one-champion-per-role assignments after each pick or undo. A lock means the remaining credible assignments agree. GRID lane preferences use inferred player roles with team and patch evidence when available. The top three picks rank on their usual-lane assignments. If existing picks cannot fill distinct roles, the app prioritizes legal picks that improve coverage and flags the unresolved roles. Credible flex notes appear as context on those cards and in **Why?**. A distinct situational flex can appear on the optional fourth card.

Set **Planned pick to protect** in Match settings to give supported counter bans a ranking bonus. The ranker can also surface threats to locked lanes, bans that shrink a repeatedly played opponent role pool, and picks that open a flex away from a revealed counter. Composition evidence recognizes poke, dive, peel, protecting a hypercarry, and side-lane pressure. These are champion-kit heuristics.

Build the local lane and jungle proximity evidence after importing GRID.

```powershell
python -m draft_room.grid.lane_scouting ..\stl-hackathon-2026-grid-starter --sample-series 60
```

The builder resolves roles from historical rosters and samples positions between minutes 4 and 9. Low jungle proximity means the allied jungler was within 2,000 map units in at most 20% of the usable snapshots. The app shows early gold in those samples. The statistic measures proximity and gold, with contributions from roamers, lane swaps, and enemy pressure still possible. The pick ranking keeps the low-jungle-attention adjustment. Flexible roles and other strategy signals appear as context in **Why?**. Bans use the earlier tuned ban policy and duo-denial weights. Restart Draft Room to load the generated local evidence.

Under Full Fearless, picking a champion makes it unavailable to both teams in every later game of the current series. The strategy compares the projected future availability of champions for each option with their recorded pick usage on both teams and configured allied comfort. The adjustment weights the remaining games by how many are expected to be played under even game odds. An ordinary in-game ban still expires. Later game outcomes and full future drafts are outside this estimate. Each card sums this up in one **Fearless effect** line after the win rate, such as "Later games: denies Azir, keeps Jinx open for us". **Why?** lists the projection for each champion.

For picks, **Later pick effect** names opponent champions that appear in the projected drafts after this slot and that the candidate clearly counters in its lane. Counter strength runs from 0 to 1. Head-to-head records need at least eight games and start counting at a z-score of 1.5, reaching full strength at 3. Lane gold needs at least five games and counts from a shrunk lead of +150 gold near 15 minutes, reaching full strength at +350. When both sources are clear they must agree. Each champion contributes its pick chance × strength, and the total is capped at 1.

The later-pick value is wired into the pick rank with a validated weight, which is currently 0. The replay below selected 0.5 for denial alone on 3,110 validation picks, a +0.10-point change in top-three agreement. On 4,210 holdout picks that weight changed 231 ranks and moved top-three agreement from 17.91% to 17.81% (95% interval −0.36 to +0.18 points). Larger weights lowered agreement on both periods. Subtracting clear counters of the candidate selected a weight of 0. The card line remains for context. These tests measure agreement with recorded pro picks, not the effect of following the advice.

```powershell
python -m draft_room.backtests.later_picks ..\stl-hackathon-2026-grid-starter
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

The **Game plan** panel stays at the top of the board. Until both teams lock five picks, it shows how many picks are in. Once the draft locks, the panel highlights and its **Open game plan** button blinks until you open it. The dialog groups the plan into five tabs:

- **Our comp plan**: the lane to play around, the lane to protect, our jungler's usual route on this champion, whether our support can roam with this bot carry, and the composition plan.
- **Counter their comp**: the opposing jungler's style (early ganker, standard clear or farm-first), first lane, start side, invade rate and scuttle side, their support's roaming, their strongest lane, and how to play into their composition.
- **Lane matchups**: Top, Mid/jungle and Bot duo. Each lane looks for GRID games with the same matchup. It prefers games where the junglers (top), the full duos (bot) or the mid/jungle pairs (mid) also match. The card reports gold at 10:00 and 15:00, early lane kills, dives under the outer turret, jungle visits and first turret, and flags rates that stand out from the league. With fewer than three direct games, it compares each champion's usual lane result instead.
- **Vision & objectives**: Control Wards and vision score by 15:00 in each team's last 12 games with telemetry, compared with the league, plus first dragon, void grubs, Rift Herald and first-turret habits.
- **Reference games**: comparable drafts with the exact five champions or same-archetype swaps, described below.

Jungle and support tendencies use the team's own games on that champion when it has at least three. Otherwise they use all teams on that champion, then the team's recent games on any champion. Each card names its scope and sample size.

The builder samples player positions every five seconds through 15:00 and ignores players while they are dead. A jungle visit counts when the jungler is in a lane or the river within 2,000 units of an enemy laner who stands between the two outer turrets. A support roam counts between 2:30 and 10:00 when the support is outside bot lane and more than 3,000 units from its bot laner. Control Wards come from purchase events with undone purchases removed. Positions show presence, not intent, so a cover, a river crossing or a lane swap can look like a gank or a roam.

The reference games look for the exact five champions and drafts with one same-role, same-archetype replacement. When the sample is sparse they can also use drafts with two same-role, same-archetype replacements. Each recommendation labels its match counts and shows a match example.

The GRID evidence compares what happened in our composition's wins and losses and scouts what worked for the opponent's composition. It uses first dragon, bot-lane kills and jungle kill credit before 12:00, kills near standing enemy outer turrets before 12:00, and top/jungle and bot/support gold around 15:00. Counts use games with telemetry for that metric. The tower signal identifies possible dive situations from player and turret positions. Composition reads are available in demo mode and when similar GRID drafts are scarce.

Build or refresh the macro evidence after importing GRID. Restart Draft Room to load the result.

```powershell
python -m draft_room.grid.macro_scouting ..\stl-hackathon-2026-grid-starter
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

GRID duo counts use drafts where the Bot and Support or Mid and Jungle could each be inferred consistently from the five champions. Pick rate uses those role-resolved team drafts as the denominator. Win rate uses the games played with the duo. Draft Room weighs outcomes with the partner relative to each champion's results with other partners, downweights sparse samples, and weighs Bot–Support more heavily than Mid–Jungle.

When a strong duo is available, recommendations can name specific picks in the same phase. A pick that would expose a heavily used partner to second bans carries a timing penalty when a supported backup is missing. An opponent that has already shown one member of a strong duo can make the remaining partner a second-phase ban target. The duo adjustments affect recommendation ranking. Their separate held-out replay is described below.

## Tune the ban and pick rankings

```powershell
python -m draft_room.backtests.tune_ranking ..\stl-hackathon-2026-grid-starter --save-weights
python -m draft_room.backtests.tune_ranking ..\stl-hackathon-2026-grid-starter --audit-weights
```

The tuner chooses a separate profile for bans and picks by reciprocal rank within the top three, using the middle validation period. The profiles are frozen before replaying the final quarter of series. The audit holds the tuned draft and role/priority weights fixed while removing scouting and Fearless signals. All reports and weights stay in the ignored `.draft-room` directory. Restart Draft Room after saving the new weights. Weight files are tied to the local import.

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

Open **AI settings** in Draft Room. To use your own key, paste it in **OpenAI API key**, optionally enter a model ID, and click **Use API key**. The default model is GPT-5 mini. The app checks the key when you send a strategy question and reports API errors alongside the local answer. API usage is billed separately to your OpenAI API project. The key lives in server memory for this browser session and is cleared when you disconnect or restart the app. Enter the key only in the local AI settings field. [OpenAI API keys](https://platform.openai.com/api-keys) · [API billing](https://help.openai.com/en/articles/9039756-managing-billing-for-chatgpt-and-the-api-platform)

For ChatGPT plan usage, select **Continue with ChatGPT** from the same dialog, sign in through OpenAI, and grant plan usage if available on your account. The app uses OpenAI's loopback flow for local apps. Either connection can be turned off for typed strategy questions while keeping the full draft and local analysis available.

ChatGPT receives the typed question, manually recorded draft and a locally computed candidate shortlist. Imported GRID rows, team history and match counts stay in the local application. The local rules engine validates actions. Access and refresh tokens stay in server memory. Sign in again after restarting the process. **Forget account** clears the local registration metadata. A hosted deployment requires a separate supported OAuth configuration. [OpenAI sign-in](https://developers.openai.com/siwc/token-sharing-open-source/sign-in) · [Inference](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)

## Import GRID history

The default **Synthetic demo** source uses invented sample drafts. For official historical data, use a GRID checkout under a license that permits your use. The hackathon starter license was tied to the event period, including judging. Check your rights before using event data after that period. Keep the checkout outside the project, and keep the generated database in its ignored runtime directory.

```powershell
python -m draft_room.grid.history ..\stl-hackathon-2026-grid-starter --team 'Cloud9 Kia' --team 'FlyQuest' --max-series 40
```

To load every team in the checkout, run the same command with no `--team` filters and `--max-series 0`.

The importer reads the series index and completed, valid game and roster metadata. It also reads Zstandard event feeds for bans when available. Games without a complete ban log still count for pick analysis. Re-importing a series replaces its entries. Reload and choose **Local GRID import** under **Scouting data**. Pick either team from the region-grouped roster in **Match settings** and save to load their respective scouting histories. Changing teams during an active series asks before clearing the draft and series results. The two teams can be from different leagues or have zero head-to-head games.

Team regions come from the regional competitions listed in GRID metadata. To refresh those regions for an existing import, run `python -m draft_room.grid.history ..\stl-hackathon-2026-grid-starter --team-directory-only`. This preserves the match database and its generated scouting artifacts. Synthetic demo settings also offer custom team names.

Scouting uses up to 36 recent games per team and prefers the configured map side with at least eight games. The candidate shortlist weighs recent pick frequency, comfort champions, roles, engage, frontline, damage mix, curated pairings, and archive-wide GRID evidence. The final rank adds the current-game draft swing and Fearless pool adjustment. The [coaching instructions](COACHING.md) explain what the assistant looks for. [GRID schema](https://github.com/cloud9esports/stl-hackathon-2026-grid-starter) · [GRID license](https://github.com/cloud9esports/stl-hackathon-2026-grid-starter/blob/main/LICENSE.md)

## Assets and verification

Team logos are referenced from the [LoL Esports 2025 handbook](https://lolesports.com/en-US/season/113470241010388072/handbook), [2026 handbook](https://lolesports.com/en-US/season/115547545029543948/handbook), and team profiles. The Zeu5 logo is referenced from the [LCS promotion page on PEM.LOL](https://pem.lol/lcs/2027/promotion). Team logos belong to their respective owners. Draft Room shows initials when a logo is unavailable.

Official square champion icons are served from Riot's Data Dragon endpoint. The five role icons in `web/roles` are the Gold position icons from Riot's developer asset pack. The app includes Riot's non-endorsement notice and works independently of the game client. Follow Riot's registration and audit process before public rollout and check asset permission for submission footage. [Riot policies](https://developer.riotgames.com/policies/general) · [Data Dragon](https://developer.riotgames.com/docs/lol#data-dragon) · [Role icon pack](https://static.developer.riotgames.com/docs/lol/ranked-positions.zip)

Run the workflow tests with `python -m unittest -v` and the JavaScript syntax check with `node --check web/app.mjs`. See [HACKATHON.md](HACKATHON.md) for Devpost submission requirements.
