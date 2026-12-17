import {$, canApply, showNotice, ui} from "./draft/shared.mjs";
import {bindCoaching, renderCoaching} from "./draft/coaching.mjs";
import {renderBoard, renderDraftScore, renderPool} from "./draft/board.mjs";
import {bindGamePlan, renderMacro} from "./draft/macro.mjs";
import {bindRecommendationTabs, renderRecommendationLoading, renderRecommendations, showRecommendation} from "./draft/recommendations.mjs";
import {bindSettings} from "./draft/settings.mjs";
import {bindSeries, renderSeriesGames} from "./series.mjs";

async function api(path, body, signal) {
  const response = await fetch(path, body === undefined ? {signal} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
    signal,
  });
  const data = await response.json();
  if (!response.ok) throw Object.assign(new Error(data.error || "Request failed."), {status: response.status});
  return data;
}

let analysisRequest;
function renderAnalysis(error = "") {
  const pending = ui.busy || !ui.result.analysis;
  const waiting = pending && !error;
  for (const panel of ["#recommendations", "#opponentRecommendations", "#draftTools"]) {
    $(panel).setAttribute("aria-busy", String(waiting));
  }
  renderDraftScore(error);
  renderMacro(error);
  renderCoaching();
  if (pending) {
    renderRecommendationLoading(error);
    for (const selector of ["#recommendationContext", "#opponentContext"]) {
      $(selector).textContent = "";
    }
    return;
  }
  renderRecommendations();
}

async function loadAnalysis() {
  const draft = ui.result;
  analysisRequest?.abort();
  const request = new AbortController();
  analysisRequest = request;
  renderAnalysis();
  try {
    const result = await api("/api/series/analysis", {id: draft.seriesId, revision: draft.revision}, request.signal);
    if (ui.result !== draft || request.signal.aborted) return;
    Object.assign(draft, result);
    renderBoard();
    renderAnalysis();
  } catch (error) {
    if (ui.result !== draft || request.signal.aborted) return;
    if (error.status === 401) series.expired(error.message);
    else renderAnalysis(error.message);
  } finally {
    if (analysisRequest === request) analysisRequest = null;
  }
}

function render(previousCount = ui.result.state.actions.length) {
  const count = ui.result.state.actions.length;
  document.body.classList.toggle("calculating", ui.busy);
  renderBoard();
  renderPool();
  renderSeriesGames();
  // Only animate committed turns. Busy renders, restored drafts and filters reuse the same board.
  if (count > previousCount) {
    for (let index = previousCount; index < count; index++) {
      document.querySelector('.slot.filled[data-turn="' + index + '"]')?.classList.add("just-locked");
    }
  }
  renderAnalysis();
}

async function operation(op, onComplete, dialogError = null) {
  if (!ui.result?.seriesId || ui.busy) return;
  const initialDraft = ui.result;
  const previousCount = ui.result.state.actions.length;
  ui.busy = true;
  showNotice();
  if (dialogError) dialogError.textContent = "";
  render();
  try {
    const {seriesId, revision} = ui.result;
    const response = await api("/api/series/action", {id: seriesId, revision, operation: op});
    const previous = ui.result;
    if (response.revision === previous.revision && previous.analysis && !response.analysis) {
      response.analysis = previous.analysis;
    }
    const sameLineups = ["team", "opponent", "source"].every(
      key => response.state.config[key] === previous.state.config[key],
    );
    if (sameLineups && !response.playerPools) {
      response.playerPools = previous.playerPools;
    }
    ui.result = response;
    if (response.notice) showNotice(response.notice);
    if (onComplete) onComplete(response);
  } catch (error) {
    if (error.status === 401) series.expired(error.message);
    else if (dialogError) dialogError.textContent = error.message;
    else showNotice(error.message);
  } finally {
    ui.busy = false;
    render(previousCount);
    if (!$("#draftScreen").hidden && !ui.result.analysis && (ui.result !== initialDraft || analysisRequest === null)) {
      loadAnalysis();
    }
  }
}

function apply(id, action = ui.result?.next) {
  if (canApply(action, id)) operation({type:"apply", id, side:action.side, kind:action.kind});
}

document.addEventListener("error", event => {
  const img = event.target;
  if (!(img instanceof HTMLImageElement) || !img.dataset.initial) return;
  const label = document.createElement("span");
  label.className = "initial";
  label.textContent = img.dataset.initial;
  img.replaceWith(label);
}, true);

const series = bindSeries(api, result => {
  ui.result = result;
  showNotice();
  render();
  loadAnalysis();
});
$("#retryAnalysis").addEventListener("click", loadAnalysis);
$("#retryGamePlan").addEventListener("click", loadAnalysis);
bindSettings(operation, series.create);
bindGamePlan();
bindCoaching();
bindRecommendationTabs();
$("#choiceActions").addEventListener("click", event => {
  const button = event.target.closest("[data-axis]");
  const turn = ui.result?.choiceTurn;
  if (turn && button && !button.disabled) {
    operation({type:"choose", team:turn.team, axis:button.dataset.axis, value:button.dataset.value});
  }
});
document.querySelectorAll(".close-dialog").forEach(button => button.addEventListener("click", ()=>button.closest("dialog").close()));
for (const [selector, opponent] of [["#recommendations", false], ["#opponentRecommendations", true]]) {
  $(selector).addEventListener("click", event => {
    const why = event.target.closest("[data-recommendation]");
    if (why) {
      showRecommendation(Number(why.dataset.recommendation), opponent);
      return;
    }
    const choice = event.target.closest("[data-apply-recommendation]");
    if (!choice || choice.disabled) return;
    if (choice.hasAttribute("data-rec-tab") && event.pointerType === "touch") return;
    const {analysis} = ui.result;
    const rows = opponent ? analysis.opponentRecommendations : analysis.recommendations;
    const action = opponent ? analysis.nextOpponent : analysis.nextUs;
    const row = rows[Number(choice.dataset.applyRecommendation)];
    if (row && action && row.kind === action.kind) apply(row.id, action);
  });
}
$("#filters").addEventListener("click", event=>{
  const button = event.target.closest("[data-role]");
  if (!button || !ui.result) return;
  ui.role = button.dataset.role;
  for (const choice of $("#filters").children) choice.setAttribute("aria-pressed", String(choice === button));
  renderPool();
});
$("#champSearch").addEventListener("input", ()=>ui.result && renderPool());
$("#availableOnly").addEventListener("change", ()=>ui.result && renderPool());
$("#compositionFilter").addEventListener("change", ()=>ui.result && renderPool());
$("#skipButton").addEventListener("click", ()=>apply(null));
$("#champGrid").addEventListener("click", event=>{
  const button = event.target.closest("[data-champ]");
  if (button && !button.disabled) apply(button.dataset.champ);
});
$("#undoButton").addEventListener("click", () => operation({type:"undo"}));
$("#clearButton").addEventListener("click", ()=>{
  if (window.confirm("Clear this game's picks and bans?"))
    operation({type:"new-game"}, () => showNotice("Draft cleared.", "info"));
});
$("#completeButton").addEventListener("click", ()=>{
  const config = ui.result.state.config;
  $('[data-winner="us"]').textContent = config.team;
  $('[data-winner="them"]').textContent = config.opponent;
  $("#resultDialog").showModal();
});
$("#resultDialog").addEventListener("click", event=>{
  const button = event.target.closest("[data-winner]");
  if (!button) return;
  $("#resultDialog").close();
  operation({type:"finish",winner:button.dataset.winner}, () => showNotice("Game recorded.", "info"));
});

async function start() {
  try {
    const data = await api("/api/bootstrap?setup=1");
    ui.initial = data;
    ui.champions = data.champions;
    ui.catalog = new Map(data.champions.map(row=>[row.id,row]));
    ui.grid = data.grid;
    ui.teams = new Map((data.teamDirectory || []).map(team => [team.name.toLowerCase(), team]));
    ui.patch = data.patch;
    const patchSelect = $("#settingsForm").elements.patch;
    patchSelect.add(new Option("Custom · manual disables", ""));
    for (const patch of data.tournamentPatches) patchSelect.add(new Option("LCS " + patch, patch));
    for (const label of data.compositionTraits) $("#compositionFilter").add(new Option(label, label));
    await series.start();
  } catch (error) {
    $("#startupError").hidden = false;
    $("#startupError").textContent = "Draft Room could not load. " + error.message;
  }
}

start();
