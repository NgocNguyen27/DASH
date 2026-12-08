import {$, escapeHtml, ui} from "./shared.mjs";

function matchSummary(scout) {
  if (!scout.matches) return "No comparable drafts";
  const counts = [[scout.exact, "exact"], [scout.oneSwap, "with one swap"], [scout.twoSwaps, "with two swaps"]]
    .filter(([n]) => n).map(([n, label]) => n + " " + label).join(" · ");
  const losses = scout.matches - scout.wins;
  return scout.wins + (scout.wins === 1 ? " win / " : " wins / ")
    + losses + (losses === 1 ? " loss · " : " losses · ") + counts;
}

function exampleDetails(example) {
  const context = [example.team + " vs " + example.opponent, example.day, "Patch " + example.patch];
  if (example.at != null) {
    const seconds = Math.floor(example.at);
    context.push(Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0") + " in game");
  }
  const changes = example.changes.map(change =>
    change.role + " · " + change.historical + " for " + change.current + " (" + change.archetype + ")");
  return '<details class="macro-example"><summary>Match example</summary><p>'
    + escapeHtml(context.join(" · ")) + "</p><p>" + escapeHtml(changes.join(" · ") || "Exact five champions")
    + "</p></details>";
}

function group(title, rows, empty, color) {
  const notes = rows.map(row => '<article class="macro-note">'
    + '<h4>' + escapeHtml(row.title) + '</h4><p>' + escapeHtml(row.action) + '</p>'
    + '<p class="macro-evidence"><span>' + (row.repeated ? "Observed pattern" : "Historical example")
    + '</span> ' + escapeHtml(row.observation + " · " + row.evidence) + '</p>'
    + exampleDetails(row.example) + '</article>').join("");
  return '<section class="macro-group" data-tone="' + color + '"><h3>' + title + "</h3>"
    + (notes || '<p class="sample">' + empty + "</p>") + "</section>";
}

export function renderMacro() {
  const macro = ui.result.analysis.macroStrategy;
  $("#macroStrategy").hidden = !macro;
  if (!macro) return;
  const intro = macro.source === "demo"
    ? "Synthetic demo · strategy from the champion kits."
    : "Local GRID macro scouting has not been built for this import.";
  const history = macro.source === "grid"
    ? '<div class="macro-samples"><p><strong>Our comp</strong> ' + escapeHtml(matchSummary(macro.ours))
      + '</p><p><strong>Opponent comp</strong> ' + escapeHtml(matchSummary(macro.opponent)) + "</p></div>"
      + group("Reuse from wins", macro.wins, "No clear signal from comparable wins.", "gain")
      + group("Watch from losses", macro.losses, "No clear signal from comparable losses.", "risk")
      + group("Opponent scouting", macro.warnings, "No clear signal from comparable opponent games.", "enemy")
    : '<p class="sample macro-intro">' + intro + "</p>";
  $("#macroContent").innerHTML = history + '<section class="macro-group macro-read"><h3>Composition read</h3>'
    + '<p><strong>Our plan</strong> ' + escapeHtml(macro.composition.plan) + "</p>"
    + '<p><strong>Prepare for</strong> ' + escapeHtml(macro.composition.watch) + "</p></section>";
}
