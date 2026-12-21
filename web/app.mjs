import {$, canApply, failedImages, showNotice, ui} from "./draft/shared.mjs";
import {bindCoaching, renderCoaching} from "./draft/coaching.mjs";
import {renderBoard, renderDraftScore, renderPool} from "./draft/board.mjs";
import {bindGamePlan, renderMacro} from "./draft/macro.mjs";
import {bindRecommendationTabs, renderRecommendationLoading, renderRecommendations, showRecommendation} from "./draft/recommendations.mjs";
import {bindSettings} from "./draft/settings.mjs";
import {bindResult, renderResult} from "./draft/result.mjs";
import {bindTour} from "./draft/tour.mjs";
import {bindOpinion, openOpinion, syncOpinion} from "./draft/opinion.mjs";
import {bindSeries, renderSeriesGames} from "./series.mjs";
import {bindPreferences, renderPreferences} from "./draft/preferences.mjs";

const ACTION_TIMEOUT = 30_000, ANALYSIS_TIMEOUT = 90_000;

// Combines the caller's signal with a timeout. timedOut() tells a timeout apart from a caller abort.
function withTimeout(signal, ms) {
  const timeout = AbortSignal.timeout?.(ms);
  if (timeout && AbortSignal.any) {
    return {signal: signal ? AbortSignal.any([signal, timeout]) : timeout, timedOut: () => timeout.aborted, done() {}};
  }
  const controller = new AbortController();
  let expired = false;
  const timer = setTimeout(() => { expired = true; controller.abort(); }, ms);
  const forward = () => controller.abort();
  if (signal?.aborted) controller.abort();
  else signal?.addEventListener("abort", forward, {once: true});
  return {signal: controller.signal, timedOut: () => expired,
    done() { clearTimeout(timer); signal?.removeEventListener("abort", forward); }};
}

async function api(path, body, signal, timeout = ACTION_TIMEOUT) {
  const limit = withTimeout(signal, timeout);
  let response, data = null;
  try {
    response = await fetch(path, body === undefined ? {signal: limit.signal} : {
      method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
      signal: limit.signal,
    });
    const text = await response.text();
    try { data = text ? JSON.parse(text) : null; } catch { data = null; }
  } catch (error) {
    if (signal?.aborted) throw error;
    if (limit.timedOut()) throw Object.assign(new Error("The request timed out."), {timeout: true});
    if (error instanceof TypeError) throw new Error("LeDAR could not be reached. Check that the app is still running.");
    throw error;
  } finally {
    limit.done();
  }
  if (!response.ok) {
    const message = typeof data?.error === "string" && data.error ? data.error : "Request failed (HTTP " + response.status + ").";
    throw Object.assign(new Error(message), {status: response.status, superseded: data?.superseded === true});
  }
  if (data === null || typeof data !== "object") throw new Error("LeDAR sent an unreadable response.");
  return data;
}

// After a 409 the saved series moved on (another tab). Retry cannot succeed, so offer a reload instead.
let conflict = false;
function showConflict(message, notice = false) {
  conflict = true;
  for (const selector of ["#retryAnalysis", "#retryGamePlan"]) $(selector).textContent = "Reload series";
  if (notice) showNotice(message, "warning", {label: "Reload series", run: () => window.location.reload()});
}

function retryAnalysis() {
  if (conflict) window.location.reload();
  else loadAnalysis();
}

let analysisRequest, analysisTimer;
function renderAnalysis(error = "") {
  const pending = ui.busy || !ui.result.analysis;
  const waiting = pending && !error;
  for (const panel of ["#recommendations", "#opponentRecommendations", "#draftTools"]) {
    $(panel).setAttribute("aria-busy", String(waiting));
  }
  renderDraftScore(error);
  renderMacro(error);
  renderCoaching();
  renderPreferences();
  if (pending) {
    renderRecommendationLoading(error);
    for (const selector of ["#recommendationContext", "#opponentContext"]) {
      $(selector).textContent = "";
    }
    return;
  }
  renderRecommendations();
}

// Debounced: rapid actions only send the last analysis request. The pending controller counts as in flight.
function loadAnalysis() {
  const draft = ui.result;
  analysisRequest?.abort();
  clearTimeout(analysisTimer);
  const request = new AbortController();
  analysisRequest = request;
  renderAnalysis();
  analysisTimer = setTimeout(() => fetchAnalysis(draft, request), 200);
}

async function fetchAnalysis(draft, request) {
  try {
    if (ui.result !== draft || request.signal.aborted) return;
    const result = await api("/api/series/analysis", {id: draft.seriesId, revision: draft.revision},
      request.signal, ANALYSIS_TIMEOUT);
    if (ui.result !== draft || request.signal.aborted) return;
    Object.assign(draft, result);
    renderBoard();
    renderAnalysis();
  } catch (error) {
    if (ui.result !== draft || request.signal.aborted) return;
    if (error.status === 401) series.expired(error.message);
    else {
      if (error.status === 409 && error.superseded) {
        // Another tab on the same series queued a newer analysis; ask again shortly instead of showing an error.
        setTimeout(() => { if (ui.result === draft && !draft.analysis && !ui.busy) loadAnalysis(); }, 800);
        return;
      }
      if (error.status === 409) showConflict(error.message);
      renderAnalysis(error.message);
    }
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
  renderPreferences();
  renderResult();
  syncOpinion();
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
  // A queued analysis for the current revision is stale once this action saves; it would race the save.
  clearTimeout(analysisTimer);
  analysisRequest?.abort();
  analysisRequest = null;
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
    else if (error.status === 409) {
      if (dialogError) dialogError.textContent = error.message;
      showConflict(error.message, true);
    }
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
  failedImages.add(img.getAttribute("src"));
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
$("#retryAnalysis").addEventListener("click", retryAnalysis);
$("#retryGamePlan").addEventListener("click", retryAnalysis);
bindSettings(operation, series.create);
bindGamePlan();
bindCoaching();
bindRecommendationTabs();
bindResult(operation);
bindPreferences(operation);
bindTour();
bindOpinion(api, id => apply(id), showRecommendation);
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
let searchTimer;
$("#champSearch").addEventListener("input", ()=>{
  clearTimeout(searchTimer);
  searchTimer = setTimeout(()=>ui.result && renderPool(), 120);
});
$("#availableOnly").addEventListener("change", ()=>ui.result && renderPool());
$("#compositionFilter").addEventListener("change", ()=>ui.result && renderPool());
$("#skipButton").addEventListener("click", ()=>apply(null));
// A click opens the engine's read on the champion first; Shift-click records it straight away.
$("#champGrid").addEventListener("click", event=>{
  const button = event.target.closest("[data-champ]");
  if (!button || button.disabled) return;
  if (event.shiftKey) apply(button.dataset.champ);
  else openOpinion(button.dataset.champ);
});
$("#undoButton").addEventListener("click", () => operation({type:"undo"}));
$("#clearButton").addEventListener("click", ()=>{
  if (window.confirm("Clear this game's picks and bans?"))
    operation({type:"new-game"}, () => showNotice("Draft cleared.", "info"));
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
    $("#startupError").textContent = "LeDAR could not load. " + error.message;
  }
}

start();

// Scrollbars stay hidden until an area scrolls (or is hovered); then the thumb shows briefly.
const scrollTimers = new WeakMap();
document.addEventListener("scroll", event => {
  const element = event.target === document ? document.documentElement : event.target;
  if (!(element instanceof Element)) return;
  element.classList.add("is-scrolling");
  window.clearTimeout(scrollTimers.get(element));
  scrollTimers.set(element, window.setTimeout(() => element.classList.remove("is-scrolling"), 900));
}, {capture: true, passive: true});
