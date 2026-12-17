# Draft Room coaching review · 16 December 2026

The most valuable change is to connect three decisions. Which trade will the opponent take? Can these five players execute our reply? What must happen on the map for that reply to work?

I reviewed the current working tree, including pending changes, from GRID history and telemetry through rules, roles, scoring, replay, cards and coaching instructions. I ran 54 tests and checked all six browser modules for syntax. I read saved draft evaluations and ran a new scouting replay. I did not rerun the full draft tuning jobs, review VODs, or collect coach ratings.

## What the local results support

The saved outcome-ranking replay covers 421 games with 4,210 decisions of each kind. The saved pick policy moved top-three agreement from 17.91% to 19.31% (paired 95% interval for the change +0.67 to +2.12 percentage points). The corresponding close-game winner-minus-loser ranking gap changed by +0.0032 with an interval of −0.0064 to +0.0135. Ban agreement was 9.69%, with the agreement candidate at 9.74%. A recorded action is one acceptable answer among several. Neither measure establishes the outcome of an unplayed draft.

### New scouting replay

Run `python -B -m review.scout_check` from the repository root. It reads the local macro artifact. Freeze 1,266 games before 24 January 2026 and evaluate 422 subsequent paired games through 13 October. The macro archive and draft replay have different inclusion criteria. Use archived role assignments to isolate scouting logic. This bypasses live role inference. Both sides count for routes and references, only blue for lane gold to avoid counting mirror images twice.

| First detected lane | Current most frequent lane | Always mid, the training mode |
|---|---:|---:|
| Team on champion | 163/364 | 210/364 |
| All teams on champion | 204/346 | 201/346 |
| Recent team games | 33/68 | 42/68 |
| Overall | 396/778 (50.9%) | 453/778 (58.2%) |

Only cases with a predicted and observed first lane enter this comparison. A detected visit can be a crossing or cover. The result tests the lane named by the scout, not gank success. These are descriptive counts with correlated observations. The fixed snapshot may particularly disadvantage recent-team estimates. Repeat with rolling updates and series-level intervals before deploying a replacement.

- Direct matchup cards called an advantage or disadvantage with measurable nonzero gold at 15 in 111 of 893 cases. The sign was correct in 66/111. Champion fallback cards got 4/11 of 236 cases. Another 137 had neither source. The fallback sample is too small for a firm judgment. A correct gold direction still cannot tell us whether allocating jungle time there improves the result.
- Only 225/844 team compositions found any reference and 48/844 found at least three, before splitting by outcome or metric. Keep these as film examples. They cannot reliably carry the plan.

## Prioritized changes

### 1. Correct the scouting claims before tuning weights

**Jungle** · `grid/macro_scouting.py:297`, `analysis/game_patterns.py:229–323, 535–545`. The detector observes proximity between 2 and 10 minutes. Missing first visits default to a very late time. Of 1,482 farm-first labels across the archive, 303 lack a detected first visit. Separate observed late visits, adequately observed games with no visit, and incomplete tracking. A lane visit after three minutes does not establish a full clear. Remove the early-invade permission inferred from farm-first alone.

The three-game cutoff lets a tiny team sample replace the champion history. In 514 test team-games the chosen lane had at most half the sample. Estimate top, mid, bot and no visit jointly. Start from patch/side rates, update with champion and player/team evidence with shrinkage, and fit the amount on earlier series. Show the two likeliest lanes and timing ranges conditional on lane. Withhold directional instructions when uncertain. Evaluate calibration, log loss, coverage and accuracy against simple baselines.

**Lane** · `analysis/game_patterns.py:172–226, 509–566`. A mid-only historical match can include unrelated junglers' gold and produce “Their mid/jungle wins the 2v2.” Bot gold includes support even when only the carries match. Unknown gold can receive the even-lane script. Match the action to the evidence tier, require enough valid observations for the specific metric, and show uncertainty. Distinguish push, kill setup, vulnerability to dives and scaling. Gold at 15 includes previous resource allocation. Use early wave position, resets, jungle proximity and summoner evidence where available. Ask for a coach tag when telemetry cannot identify the condition.

**Objectives and references** · `analysis/game_patterns.py:470–506`, `analysis/macro_strategy.py:101–176`. Securing an objective is different from setting up for it. Measure first arrival, nearby numbers, reset timing and opposite-side compensation separately. A single win can currently generate an action even with no loss comparison. Label it as a replay example. Exact five-champion matches should check role swaps too. Rank examples by opposing threats, patch and side, with a timestamp and a question to review.

### 2. Rank bans by the opponent's best remaining answer

`grid/history.py:94–123` uses up to 36 recent games with a side filter when possible. A champion frequently removed before a team can pick it looks unpopular. Reconstruct each legal opportunity from the action prefix including Fearless removals. Estimate pick demand by player, role, patch, side, slot and remaining alternatives. Keep bans against a team distinct from bans it made. Use broader priors for new rosters and show the last comparable date.

`analysis/coach.py:40–173` rewards opponent frequency and penalizes our own comfort. In the role-aware path, the generic strategy filter suppresses role squeeze, peel denial and protection for an already locked pick unless marked as planned. Some other signals still operate. Test each suppressed signal by phase before promoting it.

- **Opening bans** — Compare leaving two contested options up with removing one. On blue, identify what B1 buys and what R1/R2 can take together. On red, ask whether the resulting pair compensates for conceding B1.
- **Second bans** — Enumerate opponent role assignments and replacements. Removing the last practiced disengage support against our dive can matter more than banning the most common support if it has three equivalent substitutes. Charge the cost of losing our own reply.
- **Fearless** — Show remaining practiced options by player on both teams. Price saving a pick by the chance another game occurs and the opponent taking it now. Keep unavailable picks strictly blocked. Use coach-entered readiness for unrevealed practice picks.

### 3. Evaluate pick sequences and lineup feasibility

`analysis/coach.py:193–229, 294–303, 479–618` predicts one prefix before our turn. The three completion lines use fixed 60/20/20 weights and alternate by slot index. Later-pick chances are shared across candidates. These are scenarios, unsuitable as calibrated opponent probabilities. The saved pick policy gives draft swing, future-game and later-pick terms zero direct final weight. Stage evidence still uses records and matchups. The 12-candidate cutoff precedes final ranking.

1. Keep the current model as a fast generator. Add player-by-role readiness (practiced, situational, unavailable, unknown), approved flexes and practiced pairs. Missing stage games mean unknown. Let staff pin role assignments for the locked plan instead of always accepting the first feasible mapping in `coach.py:705`.
2. Reserve candidate slots for an approved flex, a protected blind and a denial option. Measure legal pool → role filter → shortlist → top three losses. Preserve the optional flex card until promotion proves worthwhile.
3. Search legal consecutive pairs jointly. For each candidate or pair, recompute opponent replies, then our next rotation. Start with a small number of plausible replies plus the strongest credible punish. Score expected continuation and downside separately. Cache by draft prefix and cap latency. At R5 focus on execution and the completed matchup.
4. Compare complete plans for wave clear, access to carries, peel, range, engage reliability, damage into the opposing frontline and simultaneous resource demands. Two lanes that each need first jungle cover are a conflict. Explain which lane gives up pressure and why.
5. In the browser, lead with the decision, the reply that changes it and the fallback. Keep historical rates in Why. Reconcile final and shortlist weights in separate sections. Label hypothetical opponents as projections. The chat layer should explain the same structured decision.

### 4. Produce one coherent pre-match brief

Resolve conflicts across lane, jungle, support and objective cards before rendering. Treat the following as an illustrative rehearsal, not a prediction from the archive.

> **R3 decision** — Lock our practiced support now if losing it to second bans breaks our bot push. Keep top hidden for R5. If the opponent can still flex their solo laner, prepare a safe top blind as well.
>
> **Opening** — Bot owns the first crash only if both laners can push safely. Support can move after the crash if the carry can collect the bounce safely. Mid confirms whether it can move first. Jungle covers the exposed side until the enemy start is identified.
>
> **If the push fails** — Cancel the river entry. Cover the incoming wave, reset together and trade on the other side only with top priority. Do not ask jungle to cover bot and contest top at the same time.
>
> **After lanes** — Get mid pushed before setting vision. Keep one disengage tool for their flank. If the side lane cannot safely collect, shorten the rotation and group before entering fog.

This approach follows [Dylan Falco's account of rehearsing opponent-specific drafts and game plans](https://www.invenglobal.com/articles/9069/schalke-04-coach-dylan-falco-shares-how-he-learned-to-handle-difficult-players-throughout-his-career) and [five regions' staff describing Fearless preparation and the gap between scrims and stage](https://dotesports.com/league-of-legends/news/coaches-from-five-regions-explain-how-fearless-draft-transformed-lol-esports). The scoring and evaluation proposals are engineering hypotheses.

### 5. Make the next evaluation trustworthy

- `backtests/outcome_ranking.py:265–277` builds one role snapshot through the start of holdout and reuses it on validation. `backtests/draft_strategy.py:315–325` includes pre-holdout validation games in that snapshot. Earlier validation decisions can see later role usage. Rebuild every learned artifact as of each fold. This issue does not by itself imply holdout games entered that snapshot.
- The holdout also gates saving weights. Treat this period as development data going forward. Lock a fresh chronological test after policy selection. Use paired series resampling, report patch and slot slices, and separate shortlist recall from ranking. Compare consecutive same-team picks as an unordered pair as well as in order.
- Blind reviewers to team names where practical, actual next moves, winner and model identity. Give both systems identical roster constraints. Have two coaches independently mark playable alternatives, preferred trade, strongest punish and unacceptable recommendations. Score top-three acceptable coverage, first-choice preference, avoidable critical errors and contradictory plan rate. Adjudicate disagreements separately.
- First regression cases should cover missing visits, tied routes, mid-only history with different junglers, a locked pick needing protection, a denied duo, ambiguous flex roles and conflicting jungle assignments. Keep draft legality and eligibility tests as hard gates.
