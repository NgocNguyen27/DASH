import {$, champName, escapeHtml, normalize, portrait, roleIcon, teamLogo, titleCase, ui} from "./shared.mjs";
import {teamComposition, teamPlayerPool} from "./coaching.mjs";

function flyoutState(panel, selector) {
  const flyout = panel.querySelector(selector);
  return {open: Boolean(flyout?.open), pinned: Boolean(flyout?.hasAttribute("data-pinned"))};
}

function boardSides() {
  const {state, finished} = ui.result;
  const {side, first} = finished ? state.games.at(-1) : state.config;
  return {ours: side, theirs: side === "blue" ? "red" : "blue", first};
}

function teamName(side) {
  const {config} = ui.result.state;
  return side === boardSides().ours ? config.team : config.opponent;
}

const choiceLabels = {blue:"Blue side", red:"Red side", first:"First pick", second:"Second pick"};

function renderRightOfChoice(turn) {
  $("#rightOfChoice").hidden = !turn;
  if (!turn) return;
  const {team, opponent} = ui.result.state.config;
  const chooser = turn.team === "us" ? team : opponent;
  const previousChooser = turn.team === "us" ? opponent : team;
  const axes = turn.axis ? [turn.axis] : ["side", "order"];
  $("#choicePrompt").textContent = turn.previous
    ? previousChooser + " chose " + choiceLabels[turn.previous.value].toLowerCase() + ". "
      + chooser + " chooses " + (turn.axis === "side" ? "map side." : "pick order.")
    : chooser + " lost the previous game and chooses map side or pick order.";
  $("#choiceActions").innerHTML = axes.flatMap(axis => (axis === "side" ? ["blue", "red"] : ["first", "second"])
    .map(value => '<button type="button" class="button subtle" data-axis="' + axis
      + '" data-value="' + value + '"' + (ui.busy ? " disabled" : "") + '>' + choiceLabels[value] + "</button>")).join("");
}

function renderSlots(side, kind) {
  const {state, finished} = ui.result;
  const latest = finished ? state.games.at(-1).actions : state.actions;
  const order = finished ? latest : ui.result.order;
  return order.map((turn,index) => ({turn,index})).filter(item => item.turn.side === side && item.turn.kind === kind)
    .map(({index}, i) => {
      const move = latest[index];
      const current = latest.length === index && ui.result.next;
      const label = move ? champName(move.id) : (titleCase(kind) + " " + (i + 1));
      const face = move?.id ? portrait(move.id) : '<span aria-hidden="true">' + (move ? "–" : i + 1) + "</span>";
      const lane = kind === "pick" && ui.result.analysis?.lanes?.[side]?.[move?.id];
      const laneText = lane?.role
        ? [lane.role + (lane.locked ? " · Locked" : ""), ...lane.flex.map(role => "Flex " + role)].join(" / ")
        : "Lane unresolved";
      const laneBadge = lane?.role
        ? '<strong>' + roleIcon(lane.role, lane.role + (lane.locked ? " · Locked" : ""))
          + (lane.locked ? '<span aria-hidden="true">🔒</span>' : "") + '</strong>'
          + (lane.flex.length ? '<small>' + lane.flex.map(role => roleIcon(role, "Flex " + role)).join("") + '</small>' : "")
        : "Lane ?";
      const caption = move?.id && kind === "pick" ? '<span class="pick-caption"><span class="name">'
        + escapeHtml(label) + '</span>' + (ui.result.analysis ? '<span class="lane-tag" title="'
          + escapeHtml(lane?.detail || laneText) + '">' + laneBadge + '</span>' : "") + '</span>' : "";
      return '<div class="slot' + (move?.id ? " filled" : "") + (current ? " current" : "")
        + '" data-turn="' + index + '"' + (current ? ' aria-current="step"' : '')
        + ' title="' + escapeHtml(lane ? label + " · " + laneText + " · " + lane.detail : label)
        + '" aria-label="' + escapeHtml(lane ? label + " · " + laneText : label) + '">' + face + caption + "</div>";
    }).join("");
}

export function renderBoard() {
  const {state, next, order, wins, finished, blocked, choiceTurn} = ui.result;
  const config = state.config;
  const game = state.games.length + (finished ? 0 : 1);
  const sides = boardSides();
  const matchup = config.team + " vs " + config.opponent + " · Best of " + config.format
    + (config.fearless ? " · Full Fearless" : " · Tournament Draft")
    + (config.patch ? " · Tournament patch " + config.patch : "");
  $("#matchup").textContent = matchup;
  $("#matchup").title = matchup;
  $("#turnPill").textContent = "GAME " + game;
  const turnTitle = choiceTurn ? "Right of Choice" : next ? teamName(next.side) + " to " + next.kind
    : finished ? "Series complete" : "Draft complete";
  if ($("#turnTitle").textContent !== turnTitle) $("#turnTitle").textContent = turnTitle;
  $("#undoButton").disabled = ui.busy || !state.actions.length;
  $("#clearButton").disabled = ui.busy || !state.actions.length;
  $("#skipButton").hidden = next?.kind !== "ban";
  $("#skipButton").disabled = ui.busy;
  $("#completeButton").hidden = Boolean(next || finished || choiceTurn);
  $("#completeButton").disabled = ui.busy;

  renderRightOfChoice(choiceTurn);
  $("#steps").hidden = Boolean(choiceTurn);
  $("#steps").innerHTML = ["First bans", "First picks", "Second bans", "Final picks"].map((label,index) => {
    const phase = index + 1;
    const bars = order.map((turn,index)=>({turn,index})).filter(item=>item.turn.phase === phase)
      .map(({turn,index}) => '<span class="step ' + turn.side
           + (index < state.actions.length || finished ? " passed" : "")
           + (index === state.actions.length && next ? " active" : "") + '" title="'
           + escapeHtml(teamName(turn.side) + " · " + turn.kind) + '"></span>').join("");
    return '<div class="phase"' + (next?.phase === phase ? ' aria-current="step"' : '')
      + '><div class="phase-label">' + label + '</div><div class="phase-bars">' + bars + "</div></div>";
  }).join("");

  for (const [selector, side, label, count] of [
    ["#ourTeam", sides.ours, "Our team", wins.us],
    ["#opponentTeam", sides.theirs, "Opponent", wins.them],
  ]) {
    const panel = $(selector);
    panel.dataset.side = choiceTurn ? "" : side;
    panel.classList.toggle("is-next", next?.side === side);
    const plans = !choiceTurn && ui.result.analysis?.compPlans?.[side] || [];
    const lowSupport = choiceTurn ? [] : Object.entries(ui.result.analysis?.lanes?.[side] || {})
      .filter(([, lane]) => lane.lowSupport)
      .map(([cid, lane]) => '<span title="' + escapeHtml(lane.lowSupport) + '">' + escapeHtml(lane.role + " · " + champName(cid)) + '</span>');
    const sideLabel = choiceTurn ? "Side pending" : titleCase(side) + " side" + (sides.first === side ? " · First pick" : "");
    const name = teamName(side);
    const key = selector === "#ourTeam" ? "team" : "opponent";
    const moves = finished ? state.games.at(-1).actions : state.actions;
    const picks = moves.filter(move => move.side === side && move.kind === "pick").map(move => move.id);
    panel.innerHTML = '<div class="team-label"><div class="team-identity">' + teamLogo(name)
      + '<div class="team-name"><span class="side-label">' + sideLabel + '</span><h2 title="'
      + escapeHtml(name) + '">' + escapeHtml(name) + '</h2></div></div><div class="team-meta"><span>'
      + label + ' · ' + count + (count === 1 ? ' win' : ' wins') + '</span>'
      + teamPlayerPool(key, name, flyoutState(panel, ".team-pool")) + '</div></div>'
      + '<div class="picks" aria-label="Picks">' + renderSlots(side, "pick") + '</div>'
      + '<div class="ban-row"><span>BANS</span><div class="bans">' + renderSlots(side, "ban") + '</div></div>'
      + (plans.length ? '<p class="sample comp-plans">' + escapeHtml(plans.join(" · ")) + '</p>' : "")
      + (lowSupport.length ? '<p class="sample comp-plans">Low jungle attention · ' + lowSupport.join(", ") + '</p>' : "")
      + teamComposition(key, picks, flyoutState(panel, ".team-composition"));
  }

  const fearless = Object.entries(blocked).filter(([,reason]) => reason.startsWith("Fearless"));
  $("#fearlessTray").hidden = !fearless.length;
  $("#fearlessTray").innerHTML = "<strong>Fearless locks · " + fearless.length + "</strong>" + fearless
    .map(([cid,reason]) => '<span title="' + escapeHtml(reason) + '">' + escapeHtml(champName(cid)) + "</span>").join("");
  $("#poolHint").textContent = next
    ? "Select a champion to " + next.kind + " for " + teamName(next.side) + "."
    : choiceTurn ? "Complete Right of Choice to start the draft." : "Champion selection is closed for this draft.";
}

export function renderPool() {
  const {blocked, next} = ui.result;
  const query = normalize($("#champSearch").value);
  const trait = $("#compositionFilter").value;
  const results = ui.champions.filter(row => (ui.role === "All" || row.roles.includes(ui.role))
    && (!trait || row.composition.includes(trait))
    && (!query || normalize(row.name).includes(query) || normalize(row.id).includes(query))
    && (!$("#availableOnly").checked || !blocked[row.id]));
  $("#champGrid").innerHTML = results.map(row => {
    const reason = blocked[row.id];
    const label = row.name + (reason ? " · " + reason : "");
    return '<button type="button" class="champ" data-champ="' + escapeHtml(row.id) + '" title="'
      + escapeHtml(label) + '" aria-label="' + escapeHtml(label) + '"'
      + (reason || !next || ui.busy ? " disabled" : "") + '><span class="portrait">' + portrait(row.id)
      + '</span><span class="caption">' + escapeHtml(row.name) + "</span></button>";
  }).join("") || '<p class="empty">No champions match these filters.</p>';
  $("#poolCount").textContent = results.length + " shown · " + ui.champions.length + " in catalog"
    + (ui.patch ? " · Data Dragon " + ui.patch : "");
}

const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

function popText(selector, value) {
  const field = $(selector);
  if (field.textContent === value) return;
  field.textContent = value;
  if (!value || reducedMotion.matches) return;
  field.getAnimations().forEach(animation => animation.cancel());
  field.animate([
    {opacity: .35, transform: "translateY(3px) scale(.92)"},
    {opacity: 1, transform: "translateY(0) scale(1.08)", offset: .6},
    {opacity: 1, transform: "none"},
  ], {duration: 320, easing: "ease-out"});
}

export function renderDraftScore(error = "") {
  const {analysis, state, choiceTurn} = ui.result;
  const score = analysis?.draftScore;
  const panel = $("#draftScore");
  const data = $("#draftScoreData");
  panel.dataset.source = state.config.source;
  const pending = ui.busy || !analysis;
  $("#draftScoreSkeleton").hidden = !pending || !data.hidden || Boolean(error);
  $("#draftScoreStatus").hidden = !error;
  $("#draftScoreStatusText").textContent = error;
  data.setAttribute("aria-busy", String(pending && !error));
  panel.hidden = !pending && (!score || Boolean(choiceTurn));
  if (pending) return;
  data.hidden = panel.hidden;
  if (panel.hidden) return;
  const {team, opponent} = state.config;
  panel.dataset.side = boardSides().ours;
  const phase = score.projected ? "Projected" : "Final draft";
  popText("#draftScorePhase", phase + (score.outlook ? " · GRID model" : " · 100 points"));
  popText("#draftScoreTeam", team);
  popText("#draftScoreOpponent", opponent);
  popText("#draftScoreOurs", score.ours.toFixed(1));
  popText("#draftScoreTheirs", score.opponent.toFixed(1));
  $("#draftScoreBar").setAttribute("aria-label", team + " " + score.ours + ", " + opponent + " " + score.opponent);
  $("#draftScoreFill").style.width = score.ours + "%";
  const favored = score.ours === score.opponent ? "Even draft" : (score.ours > score.opponent ? team : opponent) + " favored";
  const stage = score.projected
    ? (score.fullProjection ? "Uses projected picks and bans for both teams." : "Projection stopped when the legal pool ran out.")
    : "Based on the completed draft.";
  popText("#draftScoreFavored", favored);
  popText("#draftScoreStage", " · " + stage);
  popText("#draftScoreDrivers", score.drivers.map(driver =>
    driver.label + " favors " + (driver.points > 0 ? team : opponent) + " by " + Math.abs(driver.points).toFixed(1)
  ).join(" · "));
  renderMatchOutlook(score, team, opponent);
}

function renderMatchOutlook(score, team, opponent) {
  const {outlook} = score;
  $("#matchOutlook").hidden = !outlook;
  if (!outlook) return;

  const showSplit = (selector, ours) => {
    const oursText = ours.toFixed(1) + "%";
    const theirsText = (100 - ours).toFixed(1) + "%";
    const row = $(selector);
    popText(selector, oursText + " / " + theirsText);
    row.setAttribute("aria-label", team + " " + oursText + ", " + opponent + " " + theirsText);
  };
  showSplit("#strengthOutlook", outlook.strength);
  $("#draftOutlookRow").hidden = !score.fullProjection;
  if (score.fullProjection) showSplit("#draftOutlook", outlook.adjusted);
  const rosterNote = outlook.rostersKnown ? "Latest recorded GRID lineups" : "Roster strength unavailable for this matchup";
  const evidence = outlook.draftValidated ? "" : " · Draft benefit uncertain in backtest";
  popText("#matchOutlookNote", rosterNote + " · Through " + outlook.dataThrough + evidence);
}
