import {$, escapeHtml, ui} from "./shared.mjs";

// The poke plan's name does not say "poke", so the menu does.
const LABELS = {"Siege and zone": "Siege and zone (poke)"};

const capital = text => text[0].toUpperCase() + text.slice(1);

// Composition preferences for the current game. The composition steers pick and ban recommendations toward a team
// plan and resets when the game's result is recorded.
export function renderPreferences() {
  const select = $("#preferredComposition");
  const draft = ui.result;
  if (!draft?.state) return;
  const plans = draft.compositionPlans || [];
  if (select.options.length !== plans.length + 1) {
    select.replaceChildren(new Option("None", ""), ...plans.map(plan =>
      new Option(LABELS[plan] || plan, plan)));
  }
  const plan = draft.state.config.preferredComposition || "";
  select.value = plan;
  select.disabled = ui.busy;
  const status = draft.analysis?.preference;
  let markup = '<p class="preference-note">' + (plan
    ? "Pick and ban recommendations lean toward this plan. Resets each game."
    : "Choose a plan for the engine to draft toward this game.") + "</p>";
  if (plan && status?.plan === plan) {
    const needs = status.needs.map(need => '<li class="' + (need.met ? "is-met" : "") + '">'
      + escapeHtml(capital(need.label)) + "</li>").join("");
    const note = status.complete ? "Plan complete. Pick recommendations no longer lean toward it."
      : !status.reachable ? "Too few picks left to finish this plan."
      : status.picksLeft + " pick" + (status.picksLeft === 1 ? "" : "s") + " left.";
    const warning = status.reachable || status.complete ? "" : " is-warning";
    const threats = status.threats?.length
      ? '<p class="preference-label">Bans target</p><ul class="preference-threats">'
        + status.threats.map(label => "<li>" + escapeHtml(capital(label)) + "</li>").join("") + "</ul>"
      : "";
    markup = '<p class="preference-label">Picks need</p><ul>' + needs + '</ul><p class="preference-note'
      + warning + '">' + escapeHtml(note) + "</p>" + threats + markup;
  }
  $("#preferenceStatus").innerHTML = markup;
}

export function bindPreferences(operation) {
  $("#preferredComposition").addEventListener("change", event => {
    operation({type: "settings", config: {preferredComposition: event.target.value}});
  });
}
