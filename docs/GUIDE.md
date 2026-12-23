# User guide

Back to the [README](../README.md).

## Rehearse a draft

Accounts and series are stored on this machine in `.draft-room/series.sqlite3`, or in the folder named by `LEDAR_STATE`. The same signed-in account can open them from another browser connected to this app instance.

1. Sign in with your provisioned local account. From **My series**, choose **New series** to open match settings, then choose **Start series**. Each draft action is saved automatically. Use **Continue** in the library to resume. The sidebar lists the games and opens completed drafts for review.
2. In **Match settings**, set both teams, your Game 1 map side, first draft pick, and best-of format. Add any organizer restrictions under **Event-disabled champions**. Every champion in the catalog is otherwise available: the demo does not offer the LCS tournament-patch presets.
3. **Match prep** opens by itself for a new series, and later from the **Match prep** button in the left dock. See [Prepare the match](#prepare-the-match).
4. Click a recommendation on the active team's panel or use the center champion pool to record a pick or ban. **Why?** opens the explanation. Filter the pool by role, composition trait, or availability. **Undo** reverses the last current-game action.
5. Your team is always on the left, with the **Draft assistant** below it. The opponent is on the right, with predictions from the same ranking logic. **Draft edge** in the center compares both drafts on a 100-point bar. Open the composition line on either team's panel to see that lineup's strengths, main risk and checklist. When the other team acts first, the shortlist assumes its projected moves.
6. After all 20 slots, open the **Game plan**, then select **Record result**. Full Fearless carries forward picks made by both teams. Ordinary bans expire. With **LCS 2026 · Right of Choice**, the previous loser selects map side or draft position and the previous winner chooses the remaining setting. DASH records the two choices in sequence. To start another match, return to **My series** and choose **New series**.

The 6/6/4/4 pro snake sequence follows first draft position independently of map side. The LCS ruleset starts with manual Game 1 settings because Game 1 rights depend on the event stage. The patch presets block Shyvana on her 26.6 rework patch and Locke through his 26.13 release patch. Pick the competitive patch announced for your event. [LCS rulebook §§2.6–2.7](https://static.wikia.nocookie.net/lolesports_gamepedia_en/images/2/22/LCS_2026_Rulebook.pdf/revision/latest?cb=20260113065351#page=12) · [Riot Data Dragon](https://developer.riotgames.com/docs/lol#data-dragon) · [Patch 26.6](https://www.leagueoflegends.com/en-us/news/game-updates/league-of-legends-patch-26-6-notes/) · [Patch 26.13](https://www.leagueoflegends.com/en-us/news/game-updates/league-of-legends-patch-26-13-notes/)

## Prepare the match

- **Players and readiness** sets the five starters on both teams and marks our champions. *Ready* ranks a champion higher and lets it use the role it was practised in, even with no official games. *Situational* ranks it lower. *Not practised* removes it from our suggestions. **Picks to protect** names up to three champions we plan our draft around, most important first. Bans on their lane counters rank higher until we pick them. Changing a player uses that player's own GRID games. **Win outlook** still uses the newest official lineup.
- **Opponent report** covers the opponent's last 36 games. "Picked when open" counts the games where a champion was not banned, not taken first by the other team and not locked by Fearless, and how often they took it. *Bans to consider* combines that with their results and the player on it, and names the cost when we pick the champion too. The draft assistant ranks bans separately, so the two lists can differ.
- **Coach notes** keeps one plan for the series and a note per champion. Champion notes show on the draft card. Both go into the briefing and the player sheet. Notes and readiness are never used for the opponent's suggestions.
- **Series review** appears after the first result. It lists what to change next game, what they showed, which of their priorities are still open, what Fearless has locked and whose usual champions are running out.

## Use the game plan

**Our comp plan** starts with the jungle plan: play for one lane, cover one, leave one alone. When no lane has a measured lead, the first card says it is a default. **Players** gives each player up to three instructions, and **Print player sheet** puts them on one page with the headline and coach notes. **Copy briefing** and **Download** export the full plan as text.

## Assets and verification

Team logos are referenced from the [LoL Esports 2025 handbook](https://lolesports.com/en-US/season/113470241010388072/handbook), [2026 handbook](https://lolesports.com/en-US/season/115547545029543948/handbook), and team profiles. The Zeu5 logo is referenced from the [LCS promotion page on PEM.LOL](https://pem.lol/lcs/2027/promotion). Team logos belong to their respective owners. DASH shows initials when a logo is unavailable.

Official square champion icons are served from Riot's Data Dragon endpoint. The five role icons in `web/roles` are the Gold position icons from Riot's developer asset pack. The app includes Riot's non-endorsement notice and works independently of the game client. Follow Riot's registration and audit process before public rollout and check asset permission for submission footage. [Riot policies](https://developer.riotgames.com/policies/general) · [Data Dragon](https://developer.riotgames.com/docs/lol#data-dragon) · [Role icon pack](https://static.developer.riotgames.com/docs/lol/ranked-positions.zip)

Run the workflow tests with `python -m unittest -v` and the JavaScript syntax check with `node --check web/app.mjs`.
