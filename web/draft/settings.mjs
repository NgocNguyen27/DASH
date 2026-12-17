import {$, champName, normalize, showNotice, teamLogo, ui} from "./shared.mjs";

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

function updateDraftSettings(form) {
  const {actions, games} = ui.result.state;
  const active = actions.length > 0;
  const lcsChoices = games.length > 0 && form.elements.rules.value === "lcs";
  form.elements.side.disabled = active || lcsChoices;
  form.elements.first.disabled = active || lcsChoices;
  form.elements.rules.disabled = active;
  form.elements.patch.disabled = active || games.length > 0;
  $("#patchHelp").textContent = form.elements.patch.disabled
    ? "Start a new series to change the tournament patch."
    : "Choose the event’s patch to apply LCS champion restrictions. Add event-specific disables below.";
}

function openSettings() {
  if (!ui.result || ui.busy) return;
  const config = ui.result.state.config;
  const form = $("#settingsForm");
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

export function bindSettings(operation) {
  const settings = $("#settingsForm");
  $("#settingsButton").addEventListener("click", openSettings);
  $("#resetSeries").addEventListener("click", ()=>{
    if (!window.confirm("Clear this series and its Fearless history?")) return;
    operation({type:"new-series"}, () => {
      $("#settingsDialog").close();
      showNotice("New series started.", "info");
    }, $("#settingsError"));
  });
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
  settings.addEventListener("submit", event=>{
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    try {
      const config = Object.fromEntries(fields);
      for (const field of ["side", "first", "rules", "patch"]) {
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
      const draft = ui.result.state;
      const matchupChanged = ["team", "opponent"].some(name =>
        config[name].trim().toLowerCase() !== draft.config[name].toLowerCase());
      const resetMatchup = matchupChanged && Boolean(draft.actions.length || draft.games.length);
      if (resetMatchup && !window.confirm("Start a new series with these teams? This clears the current draft and series results.")) return;
      operation({type:"settings", config, resetMatchup}, () => $("#settingsDialog").close(), $("#settingsError"));
    } catch (error) { $("#settingsError").textContent = error.message; }
  });
}
