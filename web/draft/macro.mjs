import {$, champName, escapeHtml, ui} from "./shared.mjs";

const TABS = [
  ["ours", "Our comp plan"],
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
    + losses + (losses === 1 ? " loss · " : " losses · ") + counts;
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
    + exampleDetails(row.example) + '</article>').join("");
  return '<section class="macro-group" data-tone="' + color + '"><h3>' + title + "</h3>"
    + (notes || '<p class="sample">' + empty + "</p>") + "</section>";
}

function card(row) {
  const evidence = (row.evidence || []).map(line => "<li>" + escapeHtml(line) + "</li>").join("");
  return '<article class="plan-card" data-tone="' + escapeHtml(row.tone || "info") + '">'
    + "<h4>" + escapeHtml(row.title) + "</h4>"
    + (row.scope ? '<p class="plan-scope">' + escapeHtml(row.scope) + "</p>" : "")
    + '<p class="plan-action">' + escapeHtml(row.action) + "</p>"
    + (evidence ? '<ul class="plan-evidence">' + evidence + "</ul>" : "") + "</article>";
}

function section(title, rows, empty) {
  return '<section class="plan-section"><h3>' + escapeHtml(title) + "</h3>"
    + (rows.length ? '<div class="plan-cards">' + rows.map(card).join("") + "</div>"
      : '<p class="sample">' + escapeHtml(empty) + "</p>") + "</section>";
}

function laneCard(lane) {
  const position = 50 - Math.max(-3, Math.min(3, lane.edge || 0)) / 3 * 50;
  const notes = (lane.notes || []).map(line => "<li>" + escapeHtml(line) + "</li>").join("");
  const record = lane.wins != null ? " · " + lane.wins + "–" + (lane.games - lane.wins) + " record" : "";
  return '<article class="lane-card" data-verdict="' + escapeHtml(lane.verdict) + '">'
    + '<header><h4>' + escapeHtml(lane.label) + '</h4><span class="lane-verdict">'
    + escapeHtml(VERDICTS[lane.verdict] || lane.verdict) + "</span></header>"
    + '<div class="lane-versus"><strong>' + escapeHtml(lane.ours) + "</strong><span>vs</span><strong>"
    + escapeHtml(lane.theirs) + "</strong></div>"
    + '<div class="lane-meter" role="img" aria-label="' + escapeHtml(VERDICTS[lane.verdict] || "") + ' for us"'
    + ' data-position="' + position + '"><span class="lane-meter-fill"></span><span class="lane-meter-mark"></span></div>'
    + '<p class="plan-scope">' + escapeHtml(lane.scope + record) + "</p>"
    + (lane.action ? '<p class="plan-action">' + escapeHtml(lane.action) + "</p>" : "")
    + (notes ? '<ul class="plan-evidence">' + notes + "</ul>" : "")
    + exampleDetails(lane.example, true) + "</article>";
}

function missingPatterns(macro) {
  if (macro.source === "demo") return "Synthetic demo · lane, jungle and vision patterns need the local GRID import.";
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
    scope: "Champion-kit estimate · roles inferred",
  };
}

function earlyJungleNotes() {
  const {state, finished, analysis} = ui.result;
  const side = finished ? state.games.at(-1)?.side : state.config.side;
  return Object.entries(analysis.lanes?.[side] || {})
    .filter(([, lane]) => lane.lowSupport)
    .map(([id, lane]) => ({
      title: lane.role + " · " + champName(id),
      action: "Consider pathing away early if the lane matchup and enemy dive threat allow it.",
      scope: "Historical GRID lane samples",
      evidence: [lane.lowSupport],
    }));
}

function tabContent(macro, tab) {
  const patterns = macro.patterns;
  const missing = missingPatterns(macro);
  if (tab === "ours") {
    const read = macro.composition;
    const execution = {title: "Execution risk · " + read.execution, action: read.fallback,
      tone: read.risks.length ? "risk" : "info", evidence: read.risks,
      scope: "Fallback and coordination checks · kit estimates"};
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
        + patterns.lanes.map(laneCard).join("") + "</div>"
      : '<p class="sample">' + escapeHtml(missing) + "</p>";
  }
  if (tab === "vision") {
    const rows = patterns?.vision || [];
    return section("Opponent vision and objectives", rows.filter(row => row.tone === "enemy"), missing)
      + section("Our vision and objectives", rows.filter(row => row.tone !== "enemy"), missing);
  }
  if (macro.source !== "grid") return '<p class="sample">' + escapeHtml(missing) + "</p>";
  return '<div class="macro-samples"><p><strong>Our comp</strong> ' + escapeHtml(matchSummary(macro.ours))
    + '</p><p><strong>Opponent comp</strong> ' + escapeHtml(matchSummary(macro.opponent)) + "</p></div>"
    + group("Reuse from wins", macro.wins, "No clear signal from comparable wins.", "gain")
    + group("Watch from losses", macro.losses, "No clear signal from comparable losses.", "risk")
    + group("Opponent scouting", macro.warnings, "No clear signal from comparable opponent games.", "enemy");
}

function tabCount(macro, tab) {
  const patterns = macro.patterns || {};
  return {ours: (patterns.plan || []).length + earlyJungleNotes().length + 2, counter: (patterns.counter || []).length + 1,
    lanes: (patterns.lanes || []).length, vision: (patterns.vision || []).length,
    history: macro.wins.length + macro.losses.length + macro.warnings.length}[tab];
}

function headline(macro) {
  return macro.composition.title + " · " + macro.composition.plan;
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
  $("#gamePlanHeadline").innerHTML = '<span>Primary focus</span><strong>' + escapeHtml(headline(macro)) + "</strong>";
  $("#gamePlanTabs").innerHTML = TABS.map(([id, label]) => '<button type="button" role="tab" aria-controls="gamePlanBody" id="plan-tab-' + id
    + '" data-plan-tab="' + id + '" aria-selected="' + (plan.tab === id) + '" tabindex="' + (plan.tab === id ? 0 : -1)
    + '">' + escapeHtml(label) + '<span class="plan-count">' + tabCount(macro, id) + "</span></button>").join("");
  $("#gamePlanBody").setAttribute("aria-labelledby", "plan-tab-" + plan.tab);
  $("#gamePlanBody").innerHTML = tabContent(macro, plan.tab);
  for (const meter of $("#gamePlanBody").querySelectorAll(".lane-meter")) {
    const position = Number(meter.dataset.position);
    Object.assign(meter.querySelector(".lane-meter-fill").style,
      {left: Math.min(position, 50) + "%", width: Math.abs(50 - position) + "%"});
    meter.querySelector(".lane-meter-mark").style.left = position + "%";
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

export function bindGamePlan() {
  const dialog = $("#gamePlanDialog");
  const panel = $("#gamePlan");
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
