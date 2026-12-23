// The engine's opinion on a champion the coach clicked in the pool, before the pick or ban is recorded.
import {$, canApply, champName, escapeHtml, portrait, roleIcon, signedPoints, titleCase, ui} from "./shared.mjs";

const TONES = {top: "good", good: "good", tradeoff: "mixed", playable: "mixed", weak: "poor", risky: "poor",
  avoid: "bad", unknown: "mixed", flex: "mixed"};
// Answers for this draft position, keyed by revision and champion. Cleared when the draft moves on.
const cache = new Map();
let request = null;
let current = null;
let trail = [];
let fetchOpinion = null;
let lockIn = null;
let showEvidence = null;

function turnText(kind, side) {
  const team = side === ui.result.state.config.side ? ui.result.state.config.team : ui.result.state.config.opponent;
  return {team, verb: kind === "ban" ? "Ban" : "Pick"};
}

function list(rows, empty) {
  if (!rows.length) return '<p class="sample">' + escapeHtml(empty) + '</p>';
  return '<ul class="opinion-list">' + rows.map(row => '<li><strong>' + escapeHtml(row.label) + '</strong><p>'
    + escapeHtml(row.text) + '</p></li>').join("") + '</ul>';
}

function matchupRows(rows) {
  if (!rows.length) return "";
  return '<section class="opinion-section"><h3>Against their revealed picks</h3><ul class="opinion-matchups">'
    + rows.map(row => {
      const facts = [];
      if (row.laneGold) facts.push(signedPoints(row.laneGold.average, 0) + " gold at 15 · " + row.laneGold.games + " lane games");
      if (row.versus) facts.push(row.versus.wins + "/" + row.versus.games + " wins");
      const where = row.direct ? (row.role || "Lane") + " opponent" : row.role ? row.role : "Revealed";
      const tone = row.tone === "risk" ? (row.direct ? "Danger" : "Poor") : row.tone === "edge" ? (row.direct ? "Edge" : "Good") : "Even";
      return '<li data-tone="' + escapeHtml(row.tone) + '"><span class="rec-portrait">' + portrait(row.id) + '</span>'
        + '<div><strong>' + escapeHtml(champName(row.id)) + '<small>' + escapeHtml(where) + '</small></strong>'
        + '<p>' + escapeHtml(facts.join(" · ")) + '</p></div><span class="opinion-tone">' + tone + '</span></li>';
    }).join("") + '</ul></section>';
}

function alternativeRows(opinion) {
  if (!opinion.alternatives.length) return "";
  return '<section class="opinion-section"><h3>Engine prefers</h3><div class="opinion-alternatives">'
    + opinion.alternatives.map(row => '<button type="button" class="opinion-alt" data-opinion-champ="'
      + escapeHtml(row.id) + '"' + (ui.result.blocked[row.id] ? " disabled" : "") + '><span class="rec-portrait">'
      + portrait(row.id) + '</span><span><strong>' + escapeHtml(champName(row.id))
      + (row.flex ? '<small>Flex</small>' : "") + '</strong><span>' + escapeHtml(row.tagline || "") + '</span></span></button>')
      .join("") + '</div><p class="sample">Open one to compare its read with ' + escapeHtml(champName(opinion.id)) + '.</p></section>';
}

function verdictMarkup(opinion) {
  const {verdict} = opinion;
  const facts = [];
  if (opinion.rank && opinion.verdict.level !== "flex") {
    facts.push("Engine rank #" + opinion.rank + (opinion.considered ? " of " + opinion.considered + " scored" : ""));
  }
  if (opinion.draftDelta != null) {
    facts.push("Draft score " + signedPoints(opinion.draftDelta)
      + (opinion.bestDelta != null && opinion.best ? " · " + (opinion.rank === 1 ? "next best " : "engine's top ") + champName(opinion.best)
        + " " + signedPoints(opinion.bestDelta) : ""));
  }
  return '<div class="opinion-verdict" data-tone="' + (TONES[verdict.level] || "mixed") + '" role="status">'
    + '<span class="opinion-badge">' + escapeHtml(verdict.label) + '</span>'
    + '<p>' + escapeHtml(verdict.text) + '</p>'
    + (facts.length ? '<p class="opinion-facts">' + escapeHtml(facts.join(" · ")) + '</p>' : "") + '</div>';
}

// The read itself: shared by the pool dialog and the Overview tab of the recommendation Why? dialog.
export function readMarkup(opinion, {alternatives = true} = {}) {
  const pick = opinion.kind === "pick";
  return verdictMarkup(opinion)
    + (opinion.note ? '<p class="rec-note"><strong>Coach note</strong> ' + escapeHtml(opinion.note) + "</p>" : "")
    + '<div class="opinion-columns"><section class="opinion-section" data-tone="good"><h3>'
    + (pick ? "Why it works" : "Why ban it") + '</h3>'
    + list(opinion.strengths, "No clear advantage in the evidence.") + '</section>'
    + '<section class="opinion-section" data-tone="risk"><h3>Trade-offs</h3>'
    + list(opinion.risks, "No clear risk in the evidence.") + '</section></div>'
    + matchupRows(opinion.matchups)
    + (opinion.record ? '<section class="opinion-section"><h3>Win record</h3><p class="sample">'
      + escapeHtml(opinion.record) + '</p></section>' : "")
    + (opinion.popularity ? '<section class="opinion-section"><h3>How common it is</h3><p class="sample">'
      + escapeHtml(opinion.popularity) + ' This counts toward the rank, but it is not a reason the champion fits.</p></section>' : "")
    + (alternatives ? alternativeRows(opinion) : "");
}

// The champion's evidence tabs, when the engine shortlisted it for this turn.
function shortlisted(id) {
  const {analysis, next, state} = ui.result;
  if (!analysis || !next) return null;
  const opponent = next.side !== state.config.side;
  const turn = opponent ? analysis.nextOpponent : analysis.nextUs;
  if (!turn || turn.side !== next.side || turn.kind !== next.kind || turn.phase !== next.phase) return null;
  const rows = (opponent ? analysis.opponentRecommendations : analysis.recommendations) || [];
  // A row the engine projected past other moves first belongs to a later slot.
  const index = rows.findIndex(row => row.id === id && !row.projectedBefore?.length);
  return index < 0 ? null : {index, opponent};
}

function render(opinion) {
  const evidence = shortlisted(opinion.id);
  $("#opinionBody").innerHTML = readMarkup(opinion) + (evidence ? '<p class="opinion-evidence"><button type="button" '
    + 'class="button ghost" data-opinion-evidence>Full evidence and ranking →</button></p>' : "");
  const role = opinion.role ? roleIcon(opinion.role, opinion.role) + escapeHtml(opinion.role) + " · " : "";
  $("#opinionSubtitle").innerHTML = escapeHtml(opinion.team) + " · " + role + escapeHtml(titleCase(opinion.side))
    + " side · Phase " + opinion.phase;
}

function renderLoading() {
  $("#opinionBody").innerHTML = '<div class="opinion-loading" role="status" aria-label="Reading the engine">'
    + '<i></i><i></i><i></i><i></i></div>';
}

function renderError(message) {
  $("#opinionBody").innerHTML = '<p class="opinion-error" role="alert">' + escapeHtml(message)
    + '</p><p class="sample">You can still record the ' + (ui.result.next?.kind || "move") + '.</p>';
}

function syncActions() {
  const next = ui.result?.next;
  const button = $("#opinionLock");
  const usable = current && canApply(next, current);
  button.disabled = !usable;
  button.textContent = next ? (next.kind === "ban" ? "Ban " : "Lock in ") + champName(current) : "Draft complete";
  const back = $("#opinionBack");
  back.hidden = !trail.length;
  if (trail.length) back.textContent = "← " + champName(trail.at(-1));
}

async function load(id) {
  request?.abort();
  const draft = ui.result;
  const key = draft.revision + ":" + id;
  current = id;
  const next = draft.next;
  const {team, verb} = turnText(next.kind, next.side);
  $("#opinionPortrait").innerHTML = portrait(id);
  $("#opinionTitle").textContent = verb + " " + champName(id) + "?";
  $("#opinionSubtitle").textContent = team + " · " + titleCase(next.side) + " side · Phase " + next.phase;
  syncActions();
  if (cache.has(key)) {
    render(cache.get(key));
    return;
  }
  renderLoading();
  const controller = new AbortController();
  request = controller;
  try {
    const data = await fetchOpinion({id: draft.seriesId, revision: draft.revision, champion: id}, controller.signal);
    cache.set(key, data.opinion);
    if (request === controller && current === id && ui.result === draft) render(data.opinion);
  } catch (error) {
    if (controller.signal.aborted || current !== id) return;
    renderError(error.message || "The engine read is unavailable.");
  } finally {
    if (request === controller) request = null;
  }
}

export function openOpinion(id) {
  const next = ui.result?.next;
  if (!next || ui.busy || ui.result.blocked[id]) return;
  if (cache.size && ![...cache.keys()][0].startsWith(ui.result.revision + ":")) cache.clear();
  trail = [];
  const dialog = $("#opinionDialog");
  load(id);
  if (!dialog.open) dialog.showModal();
  $("#opinionLock").focus();
}

// The draft moved on (a move saved, undo, another game): an open dialog no longer matches the board.
export function syncOpinion() {
  const dialog = $("#opinionDialog");
  if (!dialog?.open) return;
  if (!ui.result?.next || (current && ui.result.blocked[current])) {
    dialog.close();
    return;
  }
  syncActions();
}

export function bindOpinion(api, apply, evidence) {
  fetchOpinion = (body, signal) => api("/api/series/opinion", body, signal);
  lockIn = apply;
  showEvidence = evidence;
  const dialog = $("#opinionDialog");
  $("#opinionLock").addEventListener("click", () => {
    const id = current;
    if (!id || !canApply(ui.result?.next, id)) return;
    dialog.close();
    lockIn(id);
  });
  $("#opinionBack").addEventListener("click", () => {
    const previous = trail.pop();
    if (previous) load(previous);
  });
  $("#opinionBody").addEventListener("click", event => {
    if (event.target.closest("[data-opinion-evidence]")) {
      const target = current && shortlisted(current);
      if (!target) return;
      dialog.close();
      showEvidence(target.index, target.opponent);
      return;
    }
    const choice = event.target.closest("[data-opinion-champ]");
    if (!choice || choice.disabled) return;
    trail.push(current);
    load(choice.dataset.opinionChamp);
  });
  dialog.addEventListener("close", () => {
    request?.abort();
    request = null;
    current = null;
    trail = [];
  });
}
