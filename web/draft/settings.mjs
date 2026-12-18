import {$, champName, escapeHtml, normalize, teamLogo, ui} from "./shared.mjs";

const teamFields = [["team", "Team"], ["opponent", "Opponent"]];
const customTeam = ":custom";
const otherTeams = "Other teams";

export function applyRanking(config, mode = "phase") {
  Object.assign(config, {
    rotation: true, responses: true, playerPools: true, hybrid: true,
    contextual: true, expanded: true, rerank: true, phaseWeights: true,
    executionRanking: false, banImpact: false, packages: mode === "combined",
    strategyMode: mode === "phase" || mode === "combined" ? "" : mode,
  });
}

export function rankingMode(config) {
  return config.strategyMode || (config.packages ? "combined" : "phase");
}

function selectedTeam(form, name, suffix) {
  const choice = form.elements["grid" + suffix].value;
  return choice === customTeam ? form.elements[name].value : choice;
}

function updateTeamField(form, name, suffix) {
  const custom = form.elements["grid" + suffix].value === customTeam;
  form.elements[name].disabled = !custom;
  $("#demo" + suffix + "Field").hidden = !custom;
  $("#grid" + suffix + "Logo").innerHTML = teamLogo(selectedTeam(form, name, suffix));
}

function populateTeamChoices(form, currentNames) {
  const usingGrid = form.elements.source.value === "grid" && ui.grid.teams.length > 0;
  const names = usingGrid ? ui.grid.teams : Array.from(ui.teams.values(), team => team.name);
  const alphabetical = (a, b) => a.localeCompare(b, "en", {sensitivity: "base"});
  const groups = new Map();
  for (const name of [...names].sort(alphabetical)) {
    const region = ui.teams.get(name.toLowerCase())?.region || otherTeams;
    if (!groups.has(region)) groups.set(region, []);
    groups.get(region).push(name);
  }
  const regions = [...groups.keys()].sort((a, b) =>
    Number(a === otherTeams) - Number(b === otherTeams) || alphabetical(a, b));

  for (const [name, suffix] of teamFields) {
    const select = form.elements["grid" + suffix];
    select.replaceChildren(new Option("Choose a team", ""));
    for (const region of regions) {
      const group = document.createElement("optgroup");
      group.label = region;
      group.append(...groups.get(region).map(team => new Option(team, team)));
      select.append(group);
    }
    if (!usingGrid) select.add(new Option("Custom team…", customTeam));
    const previous = currentNames[name];
    form.elements[name].value = previous;
    select.value = names.find(team => team.toLowerCase() === previous.toLowerCase())
      || (!usingGrid && previous ? customTeam : "");
    updateTeamField(form, name, suffix);
  }
}

// Inside a series, settings that can no longer change are hidden rather than shown disabled.
function updateDraftSettings(form) {
  const creating = form.dataset.creating === "true";
  const {actions, games, config} = creating ? ui.initial.state : ui.result.state;
  const active = actions.length > 0;
  const lcsChoices = games.length > 0 && form.elements.rules.value === "lcs";
  const locks = {series: !creating, rules: active, sides: active || lcsChoices, patch: active || games.length > 0};
  for (const element of form.querySelectorAll("[data-lock]")) {
    const locked = Boolean(locks[element.dataset.lock]);
    element.hidden = locked;
    for (const control of element.querySelectorAll("select, input")) control.disabled = locked;
  }
  if (!creating) for (const field of ["#demoTeamField", "#demoOpponentField"]) $(field).hidden = true;
  const notes = [];
  if (locks.sides) notes.push(lcsChoices ? "Map side and pick order follow Right of Choice after Game 1."
    : "Map side, pick order and rules are fixed while a draft is in progress.");
  if (!creating && locks.patch && config.patch) notes.push("The tournament patch is fixed once the series starts.");
  $("#settingsLockedNote").hidden = !notes.length;
  $("#settingsLockedNote").textContent = notes.join(" ");
  const summary = $("#settingsSummary");
  summary.hidden = creating;
  if (!creating) {
    const facts = ["Best of " + config.format, config.fearless ? "Full Fearless" : "Tournament draft",
      config.rules === "lcs" ? "LCS Right of Choice" : "Manual sides", config.patch ? "Patch " + config.patch : "Custom patch"];
    summary.innerHTML = '<div class="settings-teams">' + teamLogo(config.team) + "<strong>" + escapeHtml(config.team)
      + '</strong><span>vs</span><strong>' + escapeHtml(config.opponent) + "</strong>" + teamLogo(config.opponent) + "</div>"
      + '<div class="settings-facts">' + facts.map(fact => "<span>" + escapeHtml(fact) + "</span>").join("") + "</div>";
  }
}

function showSettingsTab(name, focus = false) {
  for (const tab of document.querySelectorAll("[data-settings-tab]")) {
    const selected = tab.dataset.settingsTab === name;
    tab.setAttribute("aria-selected", String(selected));
    tab.tabIndex = selected ? 0 : -1;
    const panel = document.getElementById(tab.getAttribute("aria-controls"));
    const showing = !panel.hidden;
    panel.hidden = !selected;
    if (selected && !showing && !window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      panel.animate([{opacity: 0, transform: "translateY(6px)"}, {opacity: 1, transform: "none"}],
        {duration: 260, easing: "cubic-bezier(.22,1,.36,1)"});
    }
    if (selected && focus) tab.focus();
  }
}

export function openSettings(config, creating = false) {
  if (!config || ui.busy) return;
  const form = $("#settingsForm");
  form.dataset.creating = String(creating);
  $("#settingsTitle").textContent = creating ? "New series settings" : "Match settings";
  $("#settingsSubtitle").textContent = creating ? "Choose the teams, format and tournament rules for this rehearsal."
    : "Tournament rules and the ranking engine for this rehearsal.";
  showSettingsTab("match");
  $("#saveSettings").textContent = creating ? "Start series" : "Save settings";
  for (const field of ["team","opponent","side","first","format","source","rules","patch"]) form.elements[field].value = config[field];
  for (const field of ["comfort","disabled"]) form.elements[field].value = config[field].map(champName).join(", ");
  form.elements.plannedPick.value = config.plannedPick ? champName(config.plannedPick) : "";
  form.elements.fearless.checked = config.fearless;
  form.elements.rankingMode.value = rankingMode(config);
  populateTeamChoices(form, config);
  updateDraftSettings(form);
  $("#settingsError").textContent = "";
  $("#settingsDialog").showModal();
}

function readChampionList(raw) {
  return raw.split(",").map(piece=>piece.trim()).filter(Boolean).map(piece=>{
    const row = ui.champions.find(champ=>normalize(champ.name) === normalize(piece) || normalize(champ.id) === normalize(piece));
    if (!row) throw new Error('Champion "' + piece + '" wasn’t found.');
    return row.id;
  });
}

export function bindSettings(operation, createSeries) {
  const settings = $("#settingsForm");
  $("#settingsButton").addEventListener("click", () => openSettings(ui.result?.state.config));
  settings.elements.source.addEventListener("change", () => {
    const names = Object.fromEntries(teamFields.map(([name, suffix]) =>
      [name, selectedTeam(settings, name, suffix) || settings.elements[name].value]));
    populateTeamChoices(settings, names);
  });
  for (const [name, suffix] of teamFields) {
    settings.elements["grid" + suffix].addEventListener("change", () => updateTeamField(settings, name, suffix));
    settings.elements[name].addEventListener("input", () => updateTeamField(settings, name, suffix));
  }
  settings.elements.rules.addEventListener("change", event => updateDraftSettings(event.target.form));
  const tabs = document.querySelector(".settings-tabs");
  tabs.addEventListener("click", event => {
    const tab = event.target.closest("[data-settings-tab]");
    if (tab) showSettingsTab(tab.dataset.settingsTab);
  });
  tabs.addEventListener("keydown", event => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const names = [...tabs.querySelectorAll("[data-settings-tab]")].map(tab => tab.dataset.settingsTab);
    const current = names.indexOf(tabs.querySelector('[aria-selected="true"]').dataset.settingsTab);
    const next = {ArrowRight: (current + 1) % names.length, ArrowLeft: (current + names.length - 1) % names.length,
      Home: 0, End: names.length - 1}[event.key];
    showSettingsTab(names[next], true);
  });
  settings.addEventListener("submit", event=>{
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    try {
      const config = Object.fromEntries(fields);
      // Locked fields are disabled, so FormData skips them; keep their current values.
      for (const field of ["side", "first", "rules", "patch", "format", "source"]) {
        config[field] ??= form.elements[field].value;
      }
      for (const [name, suffix] of teamFields) {
        config[name] = selectedTeam(form, name, suffix);
        delete config["grid" + suffix];
      }
      if (config.team.trim().toLowerCase() === config.opponent.trim().toLowerCase()) {
        throw new Error("Choose two different teams.");
      }
      config.format = Number(config.format);
      config.fearless = form.elements.fearless.checked;
      applyRanking(config, config.rankingMode);
      delete config.rankingMode;
      config.comfort = readChampionList(config.comfort);
      config.disabled = readChampionList(config.disabled);
      const planned = readChampionList(config.plannedPick);
      if (planned.length > 1) throw new Error("Choose one planned pick to protect.");
      config.plannedPick = planned[0] || "";
      if (form.dataset.creating === "true") createSeries(config);
      else operation({type:"settings", config}, () => $("#settingsDialog").close(), $("#settingsError"));
    } catch (error) { $("#settingsError").textContent = error.message; }
  });
}
