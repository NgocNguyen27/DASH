// Recording a game result, Right of Choice and moving on to the next game, in one panel.
import {$, escapeHtml, teamLogo, titleCase, ui} from "./shared.mjs";
import {openPrep} from "./prep.mjs";

const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
const CHOICES = {
  side: [["blue", "Blue side", "Map side"], ["red", "Red side", "Map side"]],
  order: [["first", "First pick", "Draft position"], ["second", "Second pick", "Draft position"]],
};
const panel = {winner: null, step: ""};
let run = null;

function teams() {
  const {team, opponent} = ui.result.state.config;
  return {us: team, them: opponent};
}

// The panel's step follows the series state, so it stays right after a reload.
function step() {
  const {choiceTurn, next, finished, state} = ui.result;
  if (choiceTurn) return "choice";
  if (finished) return "done";
  if (!next && state.actions.length) return "winner";
  return "next";
}

function scoreLine() {
  const {wins, state: {config}} = ui.result;
  return "Best of " + config.format + " · " + escapeHtml(config.team) + " " + wins.us + "–" + wins.them + " "
    + escapeHtml(config.opponent);
}

function teamCard(key, side, selected) {
  const name = teams()[key];
  return '<button type="button" class="result-team" data-winner="' + key + '" data-side="' + side + '" aria-pressed="'
    + selected + '"' + (ui.busy ? " disabled" : "") + '>' + teamLogo(name)
    + '<span class="result-team-name">' + escapeHtml(name) + '</span><span class="result-team-meta">'
    + (key === "us" ? "Our team" : "Opponent") + " · " + titleCase(side) + ' side</span>'
    + '<span class="result-crown" aria-hidden="true">Winner</span></button>';
}

function winnerStep() {
  const {state: {config, games}} = ui.result;
  const game = games.length + 1;
  const theirSide = config.side === "blue" ? "red" : "blue";
  return '<p class="result-lead">Who won Game ' + game + "?</p>"
    + '<div class="result-teams">' + teamCard("us", config.side, panel.winner === "us")
    + '<span class="result-vs" aria-hidden="true">VS</span>' + teamCard("them", theirSide, panel.winner === "them") + "</div>"
    + '<div class="result-foot"><p class="sample">' + scoreLine() + '</p><button type="button" class="button accent result-next" data-record'
    + (panel.winner && !ui.busy ? "" : " disabled") + '>Record Game ' + game + ' result<span class="cta-arrow" aria-hidden="true"></span></button></div>';
}

function choiceStep() {
  const {choiceTurn: turn, state: {games}} = ui.result;
  const names = teams();
  const chooser = names[turn.team];
  const game = games.length + 1;
  const axes = turn.axis ? [turn.axis] : ["side", "order"];
  const lead = turn.previous
    ? escapeHtml(names[turn.team === "us" ? "them" : "us"]) + " chose " + escapeHtml(
      [...CHOICES.side, ...CHOICES.order].find(([value]) => value === turn.previous.value)[1].toLowerCase())
      + ". " + escapeHtml(chooser) + " takes the " + (turn.axis === "side" ? "map side." : "draft position.")
    : escapeHtml(chooser) + " lost Game " + games.length + " and chooses first: map side or draft position.";
  const groups = axes.map(axis => '<div class="choice-group"><h3>' + (axis === "side" ? "Map side" : "Draft position")
    + '</h3><div class="choice-cards">' + CHOICES[axis].map(([value, label]) => '<button type="button" class="choice-card" data-axis="'
      + axis + '" data-value="' + value + '"' + (ui.busy ? " disabled" : "") + '><span class="choice-mark ' + value
      + '" aria-hidden="true"></span>' + label + "</button>").join("") + "</div></div>").join("");
  return '<div class="choice-head">' + teamLogo(chooser) + '<div><p class="result-kicker">Right of Choice · Game ' + game
    + '</p><p class="result-lead">' + escapeHtml(chooser) + " chooses</p></div></div>"
    + '<p class="choice-lead">' + lead + "</p>" + groups;
}

function nextStep() {
  const {state: {config, games}} = ui.result;
  const theirSide = config.side === "blue" ? "red" : "blue";
  const firstTeam = config.first === config.side ? config.team : config.opponent;
  const side = (name, value) => '<div class="next-side" data-side="' + value + '">' + teamLogo(name)
    + "<strong>" + escapeHtml(name) + "</strong><span>" + titleCase(value) + " side" + (name === firstTeam ? " · First pick" : "")
    + "</span></div>";
  return '<p class="result-kicker">Game ' + (games.length + 1) + ' is ready</p>'
    + '<div class="next-sides">' + side(config.team, config.side) + side(config.opponent, theirSide) + "</div>"
    + '<div class="result-foot"><p class="sample">' + scoreLine() + '</p><button type="button" class="button subtle" data-review>Series review</button>'
    + '<button type="button" class="button accent result-next" data-start>Start Game '
    + (games.length + 1) + '<span class="cta-arrow" aria-hidden="true"></span></button></div>';
}

function doneStep() {
  const {wins} = ui.result;
  const names = teams();
  const winner = wins.us > wins.them ? names.us : names.them;
  return '<div class="series-winner">' + teamLogo(winner) + '<p class="result-kicker">Series complete</p><p class="result-lead">'
    + escapeHtml(winner) + " wins " + Math.max(wins.us, wins.them) + "–" + Math.min(wins.us, wins.them) + "</p></div>"
    + '<div class="result-foot"><p class="sample">' + scoreLine() + '</p><button type="button" class="button accent" data-close>Done</button></div>';
}

export function renderResult() {
  const {next, finished, choiceTurn, state} = ui.result;
  const cta = $("#resultCta");
  cta.hidden = Boolean(next || finished || choiceTurn || !state.actions.length);
  $("#recordResult").disabled = ui.busy;
  $("#resultCtaTitle").textContent = "Record Game " + (state.games.length + 1) + " result";
  $("#resultCtaHint").textContent = "Pick the winner and set up the next game";
  $("#rightOfChoice").hidden = !choiceTurn;
  if (choiceTurn) {
    $("#choicePrompt").textContent = teams()[choiceTurn.team] + " has the Right of Choice for Game " + (state.games.length + 1) + ".";
    $("#openChoice").disabled = ui.busy;
  }
  const dialog = $("#resultDialog");
  if (!dialog.open) return;
  const current = step();
  const changed = panel.step !== current;
  panel.step = current;
  $("#resultTitle").textContent = {winner: "Record result", choice: "Right of Choice", next: "Next game", done: "Series complete"}[current];
  $("#resultSubtitle").textContent = current === "winner" ? "Game " + (state.games.length + 1) + " · pick the winning team"
    : current === "choice" ? "Set map side and draft position for the next game" : "";
  const body = $("#resultBody");
  // Rebuilding the step drops keyboard focus; put it back on the same control, or on the step's first control.
  const focused = body.contains(document.activeElement) ? document.activeElement : null;
  const match = focused ? [...focused.attributes].filter(attribute => attribute.name.startsWith("data-"))
    .map(attribute => `[${attribute.name}="${CSS.escape(attribute.value)}"]`).join("") : "";
  body.innerHTML = {winner: winnerStep, choice: choiceStep, next: nextStep, done: doneStep}[current]();
  if (focused) {
    const target = (!changed && match && body.querySelector(match))
      || body.querySelector("button:not(:disabled), [href], input:not(:disabled), [tabindex]:not([tabindex='-1'])");
    (target || dialog).focus({preventScroll: true});
  }
  if (changed && !reducedMotion.matches) {
    for (const [index, child] of [...body.children].entries()) {
      child.animate([{opacity: 0, transform: "translateY(10px)"}, {opacity: 1, transform: "none"}],
        {duration: 360, delay: 50 * index, easing: "cubic-bezier(.22,1,.36,1)", fill: "backwards"});
    }
  }
}

function open() {
  const dialog = $("#resultDialog");
  panel.step = "";
  $("#resultError").textContent = "";
  if (step() === "winner") panel.winner = null;
  if (!dialog.open) dialog.showModal();
  renderResult();
}

export function bindResult(operation) {
  run = operation;
  $("#recordResult").addEventListener("click", open);
  $("#openChoice").addEventListener("click", open);
  $("#resultBody").addEventListener("click", event => {
    const target = event.target.closest("button");
    if (!target || target.disabled || !ui.result) return;
    if (target.hasAttribute("data-review")) {
      $("#resultDialog").close();
      openPrep("review");
      return;
    }
    if (target.dataset.winner) {
      panel.winner = target.dataset.winner;
      renderResult();
    } else if (target.hasAttribute("data-record") && panel.winner) {
      run({type: "finish", winner: panel.winner}, null, $("#resultError"));
    } else if (target.dataset.axis) {
      const turn = ui.result.choiceTurn;
      if (turn) run({type: "choose", team: turn.team, axis: target.dataset.axis, value: target.dataset.value}, null, $("#resultError"));
    } else if (target.hasAttribute("data-start") || target.hasAttribute("data-close")) {
      $("#resultDialog").close();
    }
  });
}
