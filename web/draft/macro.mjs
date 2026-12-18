import {$, champName, escapeHtml, showNotice, ui} from "./shared.mjs";
import {closePopover, highlight, openPopover, popoverOpen, renderRift, resetRift, riftMarkup} from "./rift.mjs";

const TABS = [
  ["ours", "Our comp plan"],
  ["early", "Early game"],
  ["counter", "Counter their comp"],
  ["lanes", "Lane matchups"],
  ["vision", "Vision & objectives"],
  ["history", "Reference games"],
];
const VERDICTS = {advantage: "Advantage", disadvantage: "Disadvantage", even: "Even", unknown: "No data"};
const plan = {tab: "ours", key: "", viewedKey: "", macro: null};

function matchSummary(scout) {
  if (!scout.matches) return "No comparable drafts";
  const counts = [[scout.exact, "exact"], [scout.oneSwap, "with one swap"], [scout.twoSwaps, "with two swaps"]]
    .filter(([n]) => n).map(([n, label]) => n + " " + label).join(" · ");
  const losses = scout.matches - scout.wins;
  return scout.wins + (scout.wins === 1 ? " win / " : " wins / ")
    + losses + (losses === 1 ? " loss · " : " losses · ") + counts + (scout.span ? " · " + scout.span : "");
}

function exampleDetails(example, laneOnly = false) {
  if (!example) return "";
  const context = [example.team + " vs " + example.opponent, example.day, "Patch " + example.patch];
  if (example.at != null) {
    const seconds = Math.floor(example.at);
    context.push(Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0") + " in game");
  }
  const changes = example.changes.map(change =>
    change.role + " · " + change.historical + " for " + change.current + " (" + change.archetype + ")");
  return '<details class="macro-example"><summary>Match example</summary><p>'
    + escapeHtml(context.join(" · ")) + "</p><p>" + escapeHtml(laneOnly ? (example.matchScope || "Lane matchup only") : changes.join(" · ") || "Exact five champions on this team")
    + "</p></details>";
}

function group(title, rows, empty, color) {
  const notes = rows.map(row => '<article class="macro-note">'
    + '<h4>' + escapeHtml(row.title) + '</h4><p>' + escapeHtml(row.action) + '</p>'
    + '<p class="macro-evidence"><span>' + (row.repeated ? "Observed pattern" : "Historical example")
    + '</span> ' + escapeHtml(row.observation + " · " + row.evidence) + '</p>'
    + (row.conflict ? '<p class="macro-conflict">' + escapeHtml(row.conflict) + "</p>" : "")
    + exampleDetails(row.example) + '</article>').join("");
  return '<section class="macro-group" data-tone="' + color + '"><h3>' + title + "</h3>"
    + (notes || '<p class="sample">' + empty + "</p>") + "</section>";
}

// Cards that have a place on the map, in panel order. renderPlan fills it per tab.
let spots = [];

// Sample strength next to a card's scope: weak under 8 games, moderate under 20, strong from 20.
const CONFIDENCE = {strong: "Strong sample", moderate: "Moderate sample", weak: "Small sample"};
function confidenceChip(row) {
  if (!row.confidence) return "";
  return '<span class="confidence-chip" data-level="' + escapeHtml(row.confidence) + '">'
    + escapeHtml(CONFIDENCE[row.confidence] || row.confidence) + "</span>";
}

function cardBody(row) {
  const evidence = (row.evidence || []).map(line => "<li>" + escapeHtml(line) + "</li>").join("");
  return (row.scope ? '<p class="plan-scope">' + confidenceChip(row) + escapeHtml(row.scope) + "</p>" : "")
    + '<p class="plan-action">' + escapeHtml(row.action) + "</p>"
    + (evidence ? '<ul class="plan-evidence">' + evidence + "</ul>" : "");
}

// A map marker for a card, numbered in panel order. Cards without a map place get none.
function spotFor(row, html, extra = {}) {
  if (!row.map) return null;
  const id = "spot-" + spots.length;
  const kicker = (TABS.find(([key]) => key === plan.tab) || [, "Game plan"])[1];
  spots.push({id, title: row.title, tone: row.tone || "info", html, map: row.map, kicker, ...extra});
  return {id, badge: extra.badge || String(spots.length)};
}

function spotAttributes(spot) {
  return spot ? ' data-spot="' + spot.id + '" tabindex="0" role="button" aria-label="Show on map"' : "";
}

function spotBadge(spot) {
  return spot ? '<span class="plan-spot" aria-hidden="true">' + escapeHtml(spot.badge) + "</span>" : "";
}

function card(row) {
  const body = cardBody(row);
  const spot = spotFor(row, body);
  return '<article class="plan-card" data-tone="' + escapeHtml(row.tone || "info") + '"'
    + (row.quiet ? ' data-quiet="true"' : "") + spotAttributes(spot) + ">"
    + "<h4>" + spotBadge(spot) + escapeHtml(row.title) + "</h4>" + body + "</article>";
}

function section(title, rows, empty) {
  return '<section class="plan-section"><h3>' + escapeHtml(title) + "</h3>"
    + (rows.length ? '<div class="plan-cards">' + rows.map(card).join("") + "</div>"
      : '<p class="sample">' + escapeHtml(empty) + "</p>") + "</section>";
}

function laneInner(lane) {
  const position = 50 - Math.max(-3, Math.min(3, lane.edge || 0)) / 3 * 50;
  const notes = (lane.notes || []).map(line => "<li>" + escapeHtml(line) + "</li>").join("");
  const record = lane.wins != null ? " · " + lane.wins + "–" + (lane.games - lane.wins) + " record" : "";
  const role = lane.lane === "Mid" ? "Mid" : lane.lane;
  const names = plan.macro?.patterns?.names || {};
  const players = [names.ours?.[role], names.theirs?.[role]];
  return '<div class="lane-versus"><strong>' + escapeHtml(lane.ours) + "</strong><span>vs</span><strong>"
    + escapeHtml(lane.theirs) + "</strong></div>"
    + (players.some(Boolean) ? '<p class="lane-players">' + escapeHtml((players[0] || "?") + " vs " + (players[1] || "?"))
      + "</p>" : "")
    + '<div class="lane-meter" role="img" aria-label="' + escapeHtml(VERDICTS[lane.verdict] || "") + ' for us"'
    + ' data-position="' + position + '"><span class="lane-meter-fill"></span><span class="lane-meter-mark"></span></div>'
    + '<p class="plan-scope">' + confidenceChip(lane) + escapeHtml(lane.scope + record) + "</p>"
    + (lane.action ? '<p class="plan-action">' + escapeHtml(lane.action) + "</p>" : "")
    + (notes ? '<ul class="plan-evidence">' + notes + "</ul>" : "");
}

function laneSpotCard(lane) {
  const inner = laneInner(lane);
  const tone = {advantage: "gain", even: "risk", disadvantage: "enemy"}[lane.verdict] || "quiet";
  const spot = spotFor({title: lane.label, tone, map: {kind: "lane", lane: lane.lane}},
    '<p class="glass-verdict" data-verdict="' + escapeHtml(lane.verdict) + '">'
      + escapeHtml(VERDICTS[lane.verdict] || lane.verdict) + " for us</p>" + inner,
    {badge: lane.lane[0], kicker: "Lane matchup"});
  return '<article class="lane-card" data-verdict="' + escapeHtml(lane.verdict) + '"' + spotAttributes(spot) + ">"
    + '<header><h4>' + spotBadge(spot) + escapeHtml(lane.label) + '</h4><span class="lane-verdict">'
    + escapeHtml(VERDICTS[lane.verdict] || lane.verdict) + "</span></header>"
    + inner + exampleDetails(lane.example, true) + "</article>";
}

export function placeMeters(root) {
  for (const meter of root.querySelectorAll(".lane-meter")) {
    const position = Number(meter.dataset.position);
    Object.assign(meter.querySelector(".lane-meter-fill").style,
      {left: Math.min(position, 50) + "%", width: Math.abs(50 - position) + "%"});
    meter.querySelector(".lane-meter-mark").style.left = position + "%";
  }
}

function missingPatterns(macro) {
  if (macro.source === "missing") return "Build GRID macro scouting to add lane, jungle, roam and vision patterns.";
  return "Not enough GRID games with these champions to read a pattern.";
}

function compositionCard(macro, opposing) {
  const read = macro.composition;
  return {
    title: opposing ? "Against their plan · " + read.enemyTitle : read.title,
    action: opposing ? read.watch : read.plan,
    evidence: opposing ? read.enemyStrengths : read.strengths,
    tone: opposing ? "enemy" : "info",
    scope: "Champion-kit rule of thumb · not measured against game results",
  };
}

function earlyJungleNotes() {
  const {state, finished, analysis} = ui.result;
  const side = finished ? state.games.at(-1)?.side : state.config.side;
  // Don't tell a jungler to path away from a lane the matchup evidence says is losing.
  const losing = new Set((analysis.macroStrategy?.patterns?.lanes || [])
    .filter(lane => lane.planEligible && lane.verdict === "disadvantage").map(lane => lane.lane));
  return Object.entries(analysis.lanes?.[side] || {})
    .filter(([, lane]) => lane.lowSupport && !losing.has(lane.role === "Support" ? "Bot" : lane.role))
    .map(([id, lane]) => ({
      title: lane.role + " · " + champName(id),
      action: "Consider pathing away early if the lane matchup and enemy dive threat allow it.",
      scope: "Historical GRID lane samples",
      evidence: [lane.lowSupport],
      map: lane.role === "Jungle" ? {kind: "jungle", side: "ours"}
        : {kind: "lane", lane: lane.role === "Support" ? "Bot" : lane.role, side: "ours"},
    }));
}

function tabContent(macro, tab) {
  const patterns = macro.patterns;
  const missing = missingPatterns(macro);
  if (tab === "ours") {
    const read = macro.composition;
    const execution = {title: "Execution risk · " + read.execution, action: read.fallback,
      tone: read.risks.length ? "risk" : "info", evidence: read.risks,
      scope: "Kit rule of thumb · coordination checks"};
    const jungle = earlyJungleNotes();
    return section("Win condition", [compositionCard(macro, false), execution], "")
      + (jungle.length ? section("Early jungle allocation", jungle, "") : "")
      + section("Opening and lane evidence", patterns?.plan || [], missing);
  }
  if (tab === "counter") {
    return section("Deny their win condition", [compositionCard(macro, true)], "")
      + section("Opponent tendencies", patterns?.counter || [], missing);
  }
  if (tab === "lanes") {
    return patterns?.lanes?.length
      ? '<p class="sample plan-note">Each lane compares GRID games with the same matchup. The top lane prefers '
        + "games with the same junglers too. With too few direct games, it falls back to each champion's usual lane "
        + 'result. The meter leans toward the side that tends to lead at 15:00.</p><div class="lane-cards">'
        + patterns.lanes.map(laneSpotCard).join("") + "</div>"
      : '<p class="sample">' + escapeHtml(missing) + "</p>";
  }
  if (tab === "early") return earlyGame(patterns, missing);
  if (tab === "vision") {
    const rows = patterns?.vision || [];
    return section("Opponent vision and objectives", rows.filter(row => row.tone === "enemy"), missing)
      + section("Our vision and objectives", rows.filter(row => row.tone !== "enemy"), missing);
  }
  if (macro.source !== "grid") return '<p class="sample">' + escapeHtml(missing) + "</p>";
  return '<p class="sample macro-caveat">Comparable drafts show historical associations. '
    + "Team strength and patch can influence those results.</p>"
    + '<div class="macro-samples"><p><strong>Our comp</strong> ' + escapeHtml(matchSummary(macro.ours))
    + '</p><p><strong>Opponent comp</strong> ' + escapeHtml(matchSummary(macro.opponent)) + "</p></div>"
    + group("Reuse from wins", macro.wins, "No clear signal from comparable wins.", "gain")
    + group("Watch from losses", macro.losses, "No clear signal from comparable losses.", "risk")
    + group("Opponent scouting", macro.warnings, "No clear signal from comparable opponent games.", "enemy");
}

function earlyGame(patterns, missing) {
  const steps = patterns?.timeline || [];
  if (!steps.length) return '<p class="sample">' + escapeHtml(patterns ? "No early-game signals for these teams yet. "
    + "Rebuild the GRID macro data to add first blood, clears, ganks and resets." : missing) + "</p>";
  const {team, opponent} = ui.result.state.config;
  return '<p class="sample">The first 15 minutes for both teams from their recent games. Times are medians.</p>'
    + '<ol class="early-timeline">' + steps.map(step => '<li><span class="early-time">~' + clockText(step.at) + "</span>"
      + '<div class="early-body"><h4>' + escapeHtml(step.label) + "</h4>"
      + '<div class="early-sides"><p data-side="ours"><strong>' + escapeHtml(team) + "</strong> "
      + escapeHtml(step.ours || "No clear pattern") + '</p><p data-side="theirs"><strong>' + escapeHtml(opponent)
      + "</strong> " + escapeHtml(step.theirs || "No clear pattern") + "</p></div>"
      + (step.note ? '<p class="plan-scope">' + escapeHtml(step.note) + "</p>" : "") + "</div></li>").join("")
    + "</ol>";
}

function clockText(seconds) {
  const value = Math.max(0, Math.round(seconds || 0));
  return Math.floor(value / 60) + ":" + String(value % 60).padStart(2, "0");
}

// Plain-text briefing for the coaching room: copy to the clipboard or download as a file.
function briefing(macro) {
  const {team, opponent} = ui.result.state.config;
  const patterns = macro.patterns || {};
  const lines = ["LeDAR game plan · " + team + " vs " + opponent, ""];
  const chip = row => row?.confidence ? " [" + row.confidence + " sample, " + row.games + " games]" : "";
  lines.push("FOCUS: " + headline(macro) + (patterns.headline ? chip(patterns.headlineSample) : " (composition rule of thumb)"));
  for (const call of patterns.calls || []) lines.push("  - " + call.text + chip(call));
  if ((patterns.timeline || []).length) {
    lines.push("", "EARLY GAME");
    for (const step of patterns.timeline) {
      lines.push("  ~" + clockText(step.at) + " " + step.label + ": " + team + " · " + (step.ours || "no clear pattern")
        + " | " + opponent + " · " + (step.theirs || "no clear pattern"));
    }
  }
  if ((patterns.lanes || []).length) {
    lines.push("", "LANES");
    for (const lane of patterns.lanes) {
      lines.push("  " + lane.label + ": " + lane.ours + " vs " + lane.theirs + " · " + (VERDICTS[lane.verdict] || lane.verdict)
        + " · " + lane.scope);
    }
  }
  for (const [title, rows] of [["OUR PLAN", patterns.plan], ["COUNTER THEIR COMP", patterns.counter],
    ["VISION AND OBJECTIVES", (patterns.vision || []).filter(row => !row.quiet)]]) {
    if (!(rows || []).length) continue;
    lines.push("", title);
    for (const row of rows) lines.push("  - " + row.title + ": " + row.action + chip(row));
  }
  const reference = [...macro.wins, ...macro.losses, ...macro.warnings];
  if (reference.length) {
    lines.push("", "REFERENCE GAMES (historical associations)");
    for (const row of reference) lines.push("  - " + row.title + ": " + row.evidence + (row.conflict ? " · " + row.conflict : ""));
  }
  lines.push("", "COMPOSITION (rule of thumb): " + macro.composition.title + " · " + macro.composition.plan);
  return lines.join("\n");
}

async function copyBriefing() {
  if (!plan.macro) return;
  const text = briefing(plan.macro);
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const area = Object.assign(document.createElement("textarea"), {value: text});
    const focused = document.activeElement;
    $("#gamePlanDialog").append(area);
    area.select();
    let copied = false;
    try {
      copied = document.execCommand("copy");
    } catch {
      // The browser can disallow both clipboard methods.
    } finally {
      area.remove();
      focused?.focus();
    }
    if (!copied) {
      showNotice("Clipboard access is unavailable. Use Download to save the briefing.");
      return;
    }
  }
  showNotice("Briefing copied.", "info");
}

function downloadBriefing() {
  if (!plan.macro) return;
  const {team, opponent} = ui.result.state.config;
  const slug = (team + "-vs-" + opponent).toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
  const link = Object.assign(document.createElement("a"), {
    href: URL.createObjectURL(new Blob([briefing(plan.macro)], {type: "text/plain"})),
    download: "ledar-game-plan-" + slug + ".txt",
  });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function tabCount(macro, tab) {
  const patterns = macro.patterns || {};
  return {ours: (patterns.plan || []).length + earlyJungleNotes().length + 2, early: (patterns.timeline || []).length,
    counter: (patterns.counter || []).length + 1,
    lanes: (patterns.lanes || []).length, vision: (patterns.vision || []).length,
    history: macro.wins.length + macro.losses.length + macro.warnings.length}[tab];
}

// Lead with measured GRID lane evidence; fall back to the composition rule of thumb only without it.
function headline(macro) {
  return macro.patterns?.headline || macro.composition.title + " · " + macro.composition.plan;
}

function headlineMarkup(macro) {
  const evidence = Boolean(macro.patterns?.headline);
  const calls = macro.patterns?.calls || [];
  return '<span>' + (evidence ? "Primary focus · GRID evidence" : "Composition read · rule of thumb") + "</span>"
    + "<strong>" + escapeHtml(headline(macro)) + (evidence ? confidenceChip(macro.patterns.headlineSample || {}) : "")
    + "</strong>"
    + (calls.length ? '<ol class="plan-calls" aria-label="Calls for this game">' + calls.map(call =>
      "<li>" + escapeHtml(call.text) + confidenceChip(call) + "</li>").join("") + "</ol>" : "");
}

function draftKey() {
  const {seriesId, state, finished} = ui.result;
  const actions = finished ? state.games.at(-1)?.actions || [] : state.actions;
  const game = state.games.length + (finished ? 0 : 1);
  return {key: [seriesId, game, ...actions.map(move => move.kind + ":" + (move.id || ""))].join("|"),
    picks: actions.filter(move => move.kind === "pick" && move.id).length};
}

function renderPlan(macro) {
  const {team, opponent} = ui.result.state.config;
  $("#gamePlanSubtitle").textContent = team + " vs " + opponent;
  $("#gamePlanHeadline").innerHTML = headlineMarkup(macro);
  $("#gamePlanTabs").innerHTML = TABS.map(([id, label]) => '<button type="button" role="tab" aria-controls="gamePlanBody" id="plan-tab-' + id
    + '" data-plan-tab="' + id + '" aria-selected="' + (plan.tab === id) + '" tabindex="' + (plan.tab === id ? 0 : -1)
    + '">' + escapeHtml(label) + '<span class="plan-count">' + tabCount(macro, id) + "</span></button>").join("");
  $("#gamePlanBody").setAttribute("aria-labelledby", "plan-tab-" + plan.tab);
  spots = [];
  $("#gamePlanBody").innerHTML = tabContent(macro, plan.tab);
  placeMeters($("#gamePlanBody"));
  const {state, finished} = ui.result;
  const game = finished ? state.games.at(-1) : null;
  const lanes = plan.tab === "lanes" ? Object.fromEntries((macro.patterns?.lanes || []).map(lane => [lane.lane, lane.verdict])) : null;
  renderRift($("#riftStage"), {
    entries: spots, tab: plan.tab, laneVerdicts: lanes,
    focus: {ours: "ours", counter: "theirs", lanes: "both", vision: "both"}[plan.tab] || "none",
    ourSide: game ? game.side : state.config.side,
    actions: game ? game.actions : state.actions,
  });
}

function showSpot(id, focus = false) {
  openPopover(id, {focusPanel: focus});
  placeMeters($("#riftStage"));
  for (const card of $("#gamePlanBody").querySelectorAll("[data-spot]")) {
    card.classList.toggle("is-current", card.dataset.spot === id);
  }
}

export function showWorkspaceView(view) {
  $(".workspace").dataset.view = view;
  for (const button of $("#workspaceViews").querySelectorAll("button")) {
    button.setAttribute("aria-pressed", String(button.dataset.workspaceView === view));
  }
}

export function renderMacro(error = "") {
  const macro = ui.result.analysis?.macroStrategy;
  const panel = $("#gamePlan");
  const dialog = $("#gamePlanDialog");
  const pool = $("#championPool");
  const navigation = $("#workspaceViews");
  const {key, picks} = draftKey();
  const locked = picks === 10;
  const wasLocked = !panel.hidden;
  if (wasLocked !== locked) showWorkspaceView("board");
  panel.hidden = !locked;
  pool.hidden = locked;
  const boardButton = navigation.querySelector("[data-workspace-view=board]");
  boardButton.textContent = locked ? "Game plan" : "Pool";
  boardButton.setAttribute("aria-controls", locked ? panel.id : pool.id);
  for (const button of navigation.querySelectorAll('[data-workspace-view="ours"], [data-workspace-view="opponent"]')) {
    button.hidden = locked;
  }
  if (!locked || !macro) {
    if (!locked) plan.key = "";
    plan.macro = null;
    if (dialog.open) dialog.close();
  }
  if (!locked) return;
  const ready = Boolean(macro);
  panel.setAttribute("aria-busy", String(!ui.result.analysis && !error));
  $("#gamePlanButton").hidden = !ready;
  $("#retryGamePlan").hidden = ready || !error;
  panel.dataset.state = !ready ? "locked" : plan.viewedKey === key ? "ready" : "new";
  $("#gamePlanStatus").textContent = ready ? headline(macro)
    : error || (ui.result.analysis ? "Game plan is unavailable for this draft." : "Preparing the game plan…");
  if (!ready) return;
  if (plan.key !== key) plan.tab = "ours";
  if (plan.key !== key || plan.macro !== macro) {
    plan.key = key;
    plan.macro = macro;
    if (dialog.open) {
      renderPlan(macro);
      $("#gamePlanBody").scrollTop = 0;
    }
  }
}

function bindRift(dialog) {
  const stage = $("#riftStage");
  const body = $("#gamePlanBody");
  stage.innerHTML = riftMarkup();
  stage.addEventListener("click", event => {
    const spot = event.target.closest(".rift-spot");
    if (spot) return showSpot(spot.dataset.spot);
    if (event.target.closest(".glass-close") || !event.target.closest(".rift-popover")) {
      closePopover();
      for (const card of body.querySelectorAll(".is-current")) card.classList.remove("is-current");
    }
  });
  stage.addEventListener("pointerover", event => {
    const spot = event.target.closest(".rift-spot");
    if (spot && !popoverOpen()) highlight(spot.dataset.spot);
  });
  stage.addEventListener("pointerout", event => {
    if (event.target.closest(".rift-spot") && !popoverOpen()) highlight(null);
  });
  // Panel cards and map markers mirror each other.
  body.addEventListener("pointerover", event => {
    const card = event.target.closest("[data-spot]");
    if (card && !popoverOpen()) highlight(card.dataset.spot);
  });
  body.addEventListener("pointerleave", () => { if (!popoverOpen()) highlight(null); });
  body.addEventListener("click", event => {
    const card = event.target.closest("[data-spot]");
    if (card && !event.target.closest("summary, a, button")) showSpot(card.dataset.spot);
  });
  body.addEventListener("keydown", event => {
    const card = event.target.closest("[data-spot]");
    if (card && event.target === card && (event.key === "Enter" || event.key === " ")) {
      event.preventDefault();
      showSpot(card.dataset.spot, true);
    }
  });
  // Escape closes the glass card first, then the dialog.
  dialog.addEventListener("cancel", event => {
    if (closePopover()) event.preventDefault();
  });
  dialog.addEventListener("close", () => resetRift());
  // A resize moves every marker, so a placed glass card would point at the wrong spot.
  window.addEventListener("resize", () => {
    if (dialog.open && closePopover()) {
      for (const card of body.querySelectorAll(".is-current")) card.classList.remove("is-current");
    }
  });
}

export function bindGamePlan() {
  const dialog = $("#gamePlanDialog");
  const panel = $("#gamePlan");
  bindRift(dialog);
  $("#copyBriefing").addEventListener("click", copyBriefing);
  $("#downloadBriefing").addEventListener("click", downloadBriefing);
  panel.addEventListener("click", () => {
    if (!plan.macro || dialog.open) return;
    renderPlan(plan.macro);
    dialog.showModal();
    plan.viewedKey = plan.key;
    panel.dataset.state = "ready";
    $("#gamePlanBody").scrollTop = 0;
  });
  $("#workspaceViews").addEventListener("click", event => {
    const button = event.target.closest("[data-workspace-view]");
    if (button) showWorkspaceView(button.dataset.workspaceView);
  });
  const select = id => {
    if (!plan.macro) return;
    plan.tab = id;
    renderPlan(plan.macro);
    $("#gamePlanBody").scrollTop = 0;
    $("#plan-tab-" + id).focus();
  };
  $("#gamePlanTabs").addEventListener("click", event => {
    const button = event.target.closest("[data-plan-tab]");
    if (button) select(button.dataset.planTab);
  });
  $("#gamePlanTabs").addEventListener("keydown", event => {
    const index = TABS.findIndex(([id]) => id === plan.tab);
    const last = TABS.length - 1;
    const next = {ArrowRight: index === last ? 0 : index + 1, ArrowLeft: index ? index - 1 : last,
      Home: 0, End: last}[event.key];
    if (next == null) return;
    event.preventDefault();
    select(TABS[next][0]);
  });
}
