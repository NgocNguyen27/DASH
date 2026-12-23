// Match prep: the opponent report, our players and what they have ready, coach notes, and the series review.
import {$, champName, escapeHtml, normalize, portrait, roleIcon, showNotice, teamLogo, ui} from "./shared.mjs";
import {dockNextClose} from "./dock.mjs";

const ROLES = ["Top", "Jungle", "Mid", "Bot", "Support"];
const LEVELS = [
  ["", "Not set", "Ranked from match data only."],
  ["ready", "Ready", "Practised. Ranks higher as our pick, and we are less likely to ban it."],
  ["situational", "Situational", "Only when the draft asks for it. Ranks a little lower as our pick."],
  ["unpractised", "Not practised", "Never suggested as our pick."],
];
// Styled menus show each explanation under its option. Other browsers get it as a plain tooltip.
const TIP = window.CSS?.supports?.("appearance", "base-select") ? "data-tip" : "title";
// The browser's own suggestion list cannot be sized, so champion and player fields use #prepOptions instead.
const PICKER_FIELD = ' role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="prepOptions" autocomplete="off"';
const PROTECTED_PICKS = 3; // Matches PROTECTED_PICKS in state.py.
const OPEN_KEY = "dash.prep.open";
const prep = {tab: "team", report: null, key: "", error: "", loading: false};
let api = null;
let operation = null;

const count = (n, word) => n + " " + word + (n === 1 ? "" : "s");
const face = id => '<span class="rec-portrait">' + portrait(id) + "</span>";
const section = (title, body, note = "") => '<section class="prep-section"><h3>' + escapeHtml(title) + "</h3>"
  + (note ? '<p class="sample">' + escapeHtml(note) + "</p>" : "") + body + "</section>";

function reportKey() {
  const {seriesId, revision} = ui.result;
  return seriesId + ":" + revision;
}

async function load() {
  const key = reportKey();
  if (prep.key === key && (prep.report || prep.loading)) return;
  prep.key = key;
  prep.loading = true;
  prep.error = "";
  render();
  try {
    const {seriesId, revision} = ui.result;
    const {report} = await api("/api/series/report", {id: seriesId, revision});
    if (prep.key !== key) return;
    prep.report = report;
  } catch (error) {
    if (prep.key !== key) return;
    prep.error = error.message;
    prep.key = "";
  } finally {
    if (prep.key === key || prep.error) {
      prep.loading = false;
      render();
    }
  }
}

function openRate(row) {
  return row.picked + " of " + row.open;
}

function targetCard(row) {
  return '<article class="prep-target">' + face(row.id) + "<div><h4>" + escapeHtml(champName(row.id))
    + (row.role ? "<small>" + escapeHtml(row.role + (row.player ? " · " + row.player : "")) + "</small>" : "") + "</h4><ul>"
    + row.evidence.map(line => "<li>" + escapeHtml(line) + "</li>").join("") + "</ul>"
    + (row.small ? '<p class="prep-small">Small sample. Check it against what you have seen in scrims.</p>' : "")
    + "</div></article>";
}

function sideRow(name, record) {
  const text = side => record[side].wins + "–" + (record[side].games - record[side].wins);
  return "<tr><th scope=\"row\">" + escapeHtml(name) + "</th><td>" + text("blue") + "</td><td>" + text("red") + "</td></tr>";
}

function playerRow(card) {
  const top = card.top.map(row => '<li title="' + escapeHtml(champName(row.id) + " · won " + row.wins + " of " + row.games) + '">'
    + face(row.id) + "<span>" + row.wins + "/" + row.games + "</span></li>").join("");
  return '<div class="prep-player"><strong>' + roleIcon(card.role, card.role) + escapeHtml(card.name || card.role) + "</strong><ul>"
    + (top || '<li class="sample">No GRID games found</li>') + "</ul><small>" + (card.games
      ? count(card.champions, "champion") + " in " + count(card.games, "game")
        + (card.reliesOn ? " · leans on " + escapeHtml(champName(card.reliesOn)) : "") : "") + "</small></div>";
}

function reportTab(report) {
  const {headToHead: past, sides} = report;
  const targets = report.targets.length ? '<div class="prep-targets">' + report.targets.map(targetCard).join("") + "</div>"
    : '<p class="sample">No champion stands out enough to target.</p>';
  const priorities = '<table class="prep-table"><thead><tr><th scope="col">Champion</th><th scope="col">Picked when open</th>'
    + '<th scope="col">Won</th><th scope="col">Player</th></tr></thead><tbody>' + report.priorities.map(row =>
      '<tr' + (row.blocked ? ' class="is-locked"' : "") + '><th scope="row">' + face(row.id) + escapeHtml(champName(row.id))
      + "</th><td>" + openRate(row) + "</td><td>" + row.wins + " of " + row.games + "</td><td>"
      + escapeHtml(row.blocked || row.player || row.role || "–") + "</td></tr>").join("") + "</tbody></table>";
  const bans = '<ul class="prep-bans">' + report.bans.map(row => "<li>" + face(row.id) + "<span>" + escapeHtml(champName(row.id))
    + "<small>" + row.count + " of " + row.games + "</small></span></li>").join("") + "</ul>";
  const table = '<table class="prep-table"><thead><tr><th scope="col">Won–lost</th><th scope="col">Blue</th><th scope="col">Red</th></tr></thead><tbody>'
    + sideRow(report.team, sides.ours) + sideRow(report.opponent, sides.theirs)
    + (past.games ? sideRow(report.team + " vs them", past.sides) : "") + "</tbody></table>";
  const record = past.games ? report.team + " won " + past.wins + " of " + count(past.games, "game") + " between the teams. Last met "
    + past.last + "." : "These teams have not met in the imported data.";
  const habits = report.habits.map(row => '<article class="plan-card" data-tone="enemy"><h4>' + escapeHtml(row.title) + "</h4><p>"
    + escapeHtml(row.action) + "</p><ul>" + (row.evidence || []).slice(0, 3).map(line => "<li>" + escapeHtml(line) + "</li>").join("")
    + "</ul></article>").join("");
  return '<p class="sample">' + escapeHtml(report.opponent + "’s last " + count(report.games, "game") + ", won " + report.wins
      + ". Last played " + report.lastPlayed + " on patch " + report.lastPatch + ". Data runs to " + report.dataThrough + ".") + "</p>"
    + section("Bans to consider", targets, "From what they pick when they can, how they do with it, and who plays it. "
      + "The draft assistant ranks bans separately.")
    + section("Which side to take", '<p class="prep-call">' + escapeHtml(sides.advice.text) + "</p>" + table
      + '<p class="sample">' + escapeHtml(record) + "</p>")
    + section("What they pick when it is open", priorities, "Open means not banned, not taken by the other team, and not locked by Fearless.")
    + section("What they ban", bans)
    + section("Their players", report.players.map(playerRow).join(""), "Last 30 games each. Numbers are wins out of games.")
    + (habits ? section("How they play the map", '<div class="plan-cards">' + habits + "</div>") : "");
}

function readySelect(id, role, [current, label, tip]) {
  return '<select data-ready="' + escapeHtml(id) + '" data-role="' + role + '" data-level="' + current + '" title="' + label + ": " + tip
    + '" aria-label="' + escapeHtml(champName(id) + " readiness for " + role) + '"' + (ui.busy ? " disabled" : "") + ">"
    + LEVELS.map(([value, name, text]) => '<option value="' + value + '" data-level="' + value + '" ' + TIP + '="' + text + '"'
      + (value === current ? " selected" : "") + ">" + name + "</option>").join("") + "</select>";
}

function protectedPicks(planned) {
  const off = ui.busy ? " disabled" : "";
  const items = planned.map((id, index) => {
    const name = escapeHtml(champName(id));
    return "<li><b>" + (index + 1) + "</b>" + face(id) + "<span>" + name + "</span>"
      + (index ? '<button type="button" class="button ghost" data-planned-up="' + escapeHtml(id) + '" title="Move up" aria-label="Move ' + name + ' up"' + off + ">↑</button>" : "")
      + '<button type="button" class="button ghost" data-planned-remove="' + escapeHtml(id) + '" title="Remove" aria-label="Stop protecting ' + name + '"' + off + ">×</button></li>";
  }).join("");
  return '<div class="prep-protect"><h4 id="prepProtectTitle">Picks to protect</h4>'
    + (items ? '<ol aria-labelledby="prepProtectTitle">' + items + "</ol>" : "")
    + (planned.length < PROTECTED_PICKS ? '<input data-planned aria-label="Add a pick to protect"' + PICKER_FIELD + ' placeholder="Add a champion"' + off + ">" : "")
    + '<p class="sample">Up to three champions we plan our draft around, most important first. Bans on their lane counters rank higher until we pick them.</p></div>';
}

function teamTab(report) {
  const {config} = ui.result.state;
  const roster = config.roster || {team: {}, opponent: {}};
  const readiness = config.readiness || {};
  const playerName = (key, card) => roster[key]?.[card.role] || card.name || "";
  const theirSide = config.side === "blue" ? "red" : "blue";
  const nameField = (key, card) => {
    const ours = key === "team";
    return '<label class="prep-name" data-side="' + (ours ? config.side : theirSide) + '" title="' + escapeHtml(config[key])
      + '">' + teamLogo(config[key]) + "<input" + PICKER_FIELD + ' aria-label="' + escapeHtml(config[key] + " " + card.role)
      + '" data-roster="' + key + '" data-role="' + card.role + '" maxlength="32" value="'
      + escapeHtml(playerName(key, card)) + '"' + (ui.busy ? " disabled" : "") + "></label>";
  };
  const rows = report.ourPlayers.map((card, index) => {
    const marked = readiness[card.role] || {};
    const played = new Map(card.top.map(row => [row.id, row]));
    const ids = [...new Set([...Object.keys(marked), ...played.keys()])];
    const items = ids.map(id => {
      const record = played.get(id) || (card.records[id] && {wins: card.records[id][0], games: card.records[id][1]});
      return "<li>" + face(id) + '<span class="prep-champion">' + escapeHtml(champName(id)) + "<small>"
        + (record ? "Won " + record.wins + " of " + record.games : "No recent official games") + "</small></span>"
        + readySelect(id, card.role, LEVELS.find(([value]) => value === marked[id]) || LEVELS[0]) + "</li>";
    }).join("");
    return '<article class="prep-role"><h4>' + roleIcon(card.role, card.role) + card.role + "</h4>"
      + '<div class="prep-versus">' + nameField("team", card) + '<span class="prep-vs">vs</span>'
      + nameField("opponent", report.players[index]) + "</div>"
      + '<p class="prep-pool-title">' + escapeHtml(playerName("team", card) ? playerName("team", card) + "’s champions" : "Our champions")
      + '</p><ul class="prep-ready">' + items + "</ul>"
      + '<form class="prep-add" data-role="' + card.role + '"><input name="champion"' + PICKER_FIELD + ' placeholder="Add a scrim pick" aria-label="Add a scrim pick for '
      + card.role + '"><button class="button subtle" type="submit"' + (ui.busy ? " disabled" : "") + ">Add as ready</button></form></article>";
  }).join("");
  return protectedPicks(config.plannedPicks) + '<p class="sample">Ready picks rank higher and can use the role they were practised in. Situational picks rank lower. '
    + "Champions marked not practised are never suggested to us. Changing a player uses that player’s own GRID games; "
    + "Win outlook still uses the newest official lineup.</p>" + '<div class="prep-roles">' + rows + "</div>";
}

function notesTab() {
  const notes = ui.result.state.config.notes || {plan: "", champions: {}};
  const rows = Object.entries(notes.champions).map(([id, text]) => "<li>" + face(id) + '<label><span>' + escapeHtml(champName(id))
    + '</span><input data-note="' + escapeHtml(id) + '" maxlength="240" value="' + escapeHtml(text) + '"></label>'
    + '<button type="button" class="button ghost" data-note-remove="' + escapeHtml(id) + '" aria-label="Remove the note on '
    + escapeHtml(champName(id)) + '">×</button></li>').join("");
  return '<label class="prep-plan-note"><span>Plan for this series</span><textarea data-note-plan rows="5" maxlength="1200" placeholder="What we want to test, and what we refuse to give them.">'
    + escapeHtml(notes.plan) + "</textarea></label>"
    + section("Champion notes", '<ul class="prep-notes">' + rows + "</ul>"
      + '<form class="prep-add" data-note-form><input name="champion"' + PICKER_FIELD + ' placeholder="Champion" aria-label="Champion"><input name="text" maxlength="240" placeholder="Note" aria-label="Note"><button class="button subtle" type="submit">Add note</button></form>',
    "Shown on the champion’s card in the draft, and carried into the briefing and player sheet.");
}

function reviewTab(report) {
  const {review} = report;
  if (!review) return '<p class="sample">The review appears here after the first game.</p>';
  const list = (rows, empty) => rows.length ? "<ul>" + rows.map(text => "<li>" + escapeHtml(text) + "</li>").join("") + "</ul>"
    : '<p class="sample">' + escapeHtml(empty) + "</p>";
  const faces = ids => '<span class="prep-faces">' + ids.map(id => '<span title="' + escapeHtml(champName(id)) + '">' + face(id) + "</span>").join("") + "</span>";
  const games = review.games.map(game => '<article class="prep-game" data-won="' + game.won + '"><h4>Game ' + game.number + " · "
    + (game.won ? "Won" : "Lost") + " on " + game.side + "</h4><p>" + escapeHtml(report.team) + faces(game.ours) + "<small>"
    + escapeHtml(game.ourPlan) + "</small></p><p>" + escapeHtml(report.opponent) + faces(game.theirs) + "<small>" + escapeHtml(game.theirPlan)
    + "</small></p>" + (game.unexpected.length ? '<p class="sample">Outside their usual picks: '
      + escapeHtml(game.unexpected.map(champName).join(", ")) + ".</p>" : "") + "</article>").join("");
  return section(ui.result.finished ? "Take into the next series" : "Change next game", list(review.changes, "Nothing in the last games asks for a change."))
    + section("What they showed", '<div class="prep-games">' + games + "</div>")
    + section("Still open from their priorities", review.stillOpen.length ? faces(review.stillOpen) : '<p class="sample">None of their top priorities is left.</p>')
    + (review.locked.length ? section("Locked for the series", faces(review.locked)) : "")
    + (review.thin.length ? section("Pools running thin", list(review.thin.map(row => (row.name || row.role) + " (" + row.role.toLowerCase() + ", "
      + (row.owner === "ours" ? report.team : report.opponent) + "): " + (row.left.length ? row.left.map(champName).join(", ") + " left of their usual five."
        : "none of their usual five left.")), "")) : "");
}

const TABS = [["team", "Players and readiness"], ["report", "Opponent report"], ["notes", "Coach notes"], ["review", "Series review"]];

function render() {
  const dialog = $("#prepDialog");
  if (!dialog.open || !ui.result?.state) return;
  closeOptions();
  const {state} = ui.result;
  const tabs = TABS.filter(([id]) => id !== "review" || state.games.length);
  if (!tabs.some(([id]) => id === prep.tab)) prep.tab = "team";
  $("#prepSubtitle").textContent = state.config.team + " vs " + state.config.opponent;
  $("#prepTabs").innerHTML = tabs.map(([id, label]) => '<button type="button" role="tab" id="prep-tab-' + id + '" data-prep-tab="' + id
    + '" aria-controls="prepBody" aria-selected="' + (prep.tab === id) + '" tabindex="' + (prep.tab === id ? 0 : -1) + '">' + label + "</button>").join("");
  const body = $("#prepBody");
  body.setAttribute("aria-labelledby", "prep-tab-" + prep.tab);
  body.setAttribute("aria-busy", String(prep.loading));
  const report = prep.report;
  if (prep.tab === "notes") body.innerHTML = notesTab();
  else if (prep.error) body.innerHTML = '<p class="form-error" role="alert">' + escapeHtml(prep.error) + "</p>";
  else if (!report) body.innerHTML = '<p class="sample" role="status">Reading their games…</p>';
  else if (!report.ready) body.innerHTML = '<p class="sample">' + escapeHtml(report.message) + "</p>";
  else body.innerHTML = {report: reportTab, team: teamTab, review: reviewTab}[prep.tab](report);
}

export function openPrep(tab = "team") {
  if (!ui.result?.seriesId) return;
  prep.tab = tab;
  const dialog = $("#prepDialog");
  if (!dialog.open) dialog.showModal();
  render();
  $("#prepBody").scrollTop = 0;
  load();
}

// A new series opens Match prep once, before the first ban.
export function markPrepForNewSeries() {
  try { sessionStorage.setItem(OPEN_KEY, "1"); } catch { /* The Match prep button still opens it. */ }
}

export function offerPrep() {
  let open = false;
  try {
    open = sessionStorage.getItem(OPEN_KEY) === "1";
    sessionStorage.removeItem(OPEN_KEY);
  } catch { /* Storage is blocked: do not open it uninvited. */ }
  const {state} = ui.result;
  if (!open || state.actions.length || state.games.length) return;
  dockNextClose($("#prepDialog"), $("#prepButton"));
  openPrep();
}

function champion(text) {
  const wanted = normalize(text);
  return ui.champions.find(row => normalize(row.name) === wanted || normalize(row.id) === wanted)?.id;
}

const picker = {field: null, active: -1};
// A click on these fields lists every choice, and choosing one saves it.
const savesChoice = field => field.matches("[data-roster], [data-planned]");

function closeOptions() {
  if (!picker.field) return;
  picker.field.setAttribute("aria-expanded", "false");
  picker.field.removeAttribute("aria-activedescendant");
  picker.field = null;
  $("#prepOptions").hidePopover();
}

function markOption(index) {
  const options = [...$("#prepOptions").querySelectorAll("[role=option]")];
  picker.active = options.length && index >= 0 ? index % options.length : -1;
  options.forEach((option, i) => option.setAttribute("aria-selected", String(i === picker.active)));
  const option = options[picker.active];
  if (!option) return picker.field.removeAttribute("aria-activedescendant");
  picker.field.setAttribute("aria-activedescendant", option.id);
  option.scrollIntoView({block: "nearest"});
}

// Opens below the field, or above it when the space below is too short, such as over a phone keyboard.
function placeOptions() {
  if (!picker.field) return;
  const list = $("#prepOptions");
  const rect = picker.field.getBoundingClientRect();
  const view = window.visualViewport;
  const top = view?.offsetTop || 0;
  const bottom = top + (view?.height || window.innerHeight);
  const above = rect.bottom + 4 + list.offsetHeight > bottom && rect.top - top > bottom - rect.bottom;
  list.style.left = Math.max(8, Math.min(rect.left, window.innerWidth - list.offsetWidth - 8)) + "px";
  list.style.top = (above ? Math.max(top + 4, rect.top - 4 - list.offsetHeight) : rect.bottom + 4) + "px";
}

function openOptions(field, showAll = false) {
  const list = $("#prepOptions");
  const {roster, role} = field.dataset;
  const wanted = showAll ? "" : normalize(field.value);
  const rows = (roster ? (prep.report?.names[roster]?.[role] || []).map(name => ({name})) : ui.champions.slice())
    .filter(row => normalize(row.name).includes(wanted));
  // Names that start with the typed text come first.
  if (wanted) rows.sort((a, b) => normalize(b.name).startsWith(wanted) - normalize(a.name).startsWith(wanted));
  list.innerHTML = rows.map((row, index) => '<li role="option" id="prep-option-' + index + '" aria-selected="false" data-name="'
    + escapeHtml(row.name) + '">' + (roster ? "" : face(row.id)) + escapeHtml(row.name) + "</li>").join("")
    || '<li class="prep-no-option" role="presentation">' + (roster ? "Not in this team’s games. You can still use this name." : "No champion found") + "</li>";
  list.setAttribute("aria-label", roster ? "Players" : "Champions");
  list.dataset.kind = roster ? "players" : "champions";
  if (picker.field !== field) {
    closeOptions();
    picker.field = field;
    field.setAttribute("aria-expanded", "true");
    list.showPopover();
  }
  list.scrollTop = 0;
  placeOptions();
  markOption(wanted && !roster ? 0 : -1); // A new player's name must not turn into a similar known one.
}

function chooseOption(option) {
  const {field} = picker;
  field.value = option.dataset.name;
  closeOptions();
  if (savesChoice(field)) field.dispatchEvent(new Event("change", {bubbles: true}));
}

function bindOptions() {
  const list = $("#prepOptions");
  const body = $("#prepBody");
  const isField = element => element.matches?.("input[role=combobox]");
  body.addEventListener("click", event => { if (isField(event.target)) openOptions(event.target, savesChoice(event.target)); });
  body.addEventListener("input", event => { if (isField(event.target)) openOptions(event.target); });
  body.addEventListener("focusout", closeOptions);
  body.addEventListener("keydown", event => {
    const field = event.target;
    if (!isField(field)) return;
    const step = {ArrowDown: 1, ArrowUp: -1}[event.key];
    if (step) {
      event.preventDefault();
      if (!picker.field) return openOptions(field, savesChoice(field));
      const total = list.querySelectorAll("[role=option]").length;
      markOption(picker.active < 0 ? (step > 0 ? 0 : total - 1) : (picker.active + step + total) % (total || 1));
    } else if (event.key === "Escape" && picker.field) {
      event.preventDefault(); // Closes the list, not Match prep.
      closeOptions();
    } else if (event.key === "Enter" && picker.field) {
      const option = list.querySelector("[aria-selected=true]");
      // A full name is already a choice, so Enter adds it. Otherwise Enter completes the name first.
      if (!option || option.dataset.name === field.value) return closeOptions();
      event.preventDefault();
      chooseOption(option);
    }
  });
  list.addEventListener("mousedown", event => event.preventDefault()); // Keeps the field focused.
  list.addEventListener("click", event => {
    const option = event.target.closest("[role=option]");
    if (option && picker.field) chooseOption(option);
  });
  body.addEventListener("scroll", placeOptions);
  window.addEventListener("resize", placeOptions);
  window.visualViewport?.addEventListener("resize", placeOptions);
  $("#prepDialog").addEventListener("close", closeOptions);
}

// Saving returns a new revision, so reload the report for the changed roster and redraw at the same scroll position.
function save(config, message) {
  const top = $("#prepBody").scrollTop;
  operation({type: "settings", config}, () => {
    showNotice(message, "info");
    render();
    $("#prepBody").scrollTop = top;
    load().then(() => { $("#prepBody").scrollTop = top; });
  });
}

function setReadiness(role, id, level) {
  const readiness = structuredClone(ui.result.state.config.readiness || {});
  readiness[role] = {...readiness[role]};
  if (level) readiness[role][id] = level;
  else delete readiness[role][id];
  save({readiness}, champName(id) + " saved.");
}

function protectPicks(plannedPicks, message) {
  save({plannedPicks}, message);
}

function saveNotes(change) {
  const notes = structuredClone(ui.result.state.config.notes || {plan: "", champions: {}});
  change(notes);
  save({notes}, "Note saved.");
}

export function bindPrep(request, run) {
  api = request;
  operation = run;
  bindOptions();
  $("#prepButton").addEventListener("click", () => openPrep());
  $("#prepTabs").addEventListener("click", event => {
    const tab = event.target.closest("[data-prep-tab]");
    if (!tab) return;
    prep.tab = tab.dataset.prepTab;
    render();
    $("#prepBody").scrollTop = 0;
  });
  $("#prepTabs").addEventListener("keydown", event => {
    const step = {ArrowRight: 1, ArrowLeft: -1}[event.key];
    if (!step) return;
    event.preventDefault();
    const tabs = [...$("#prepTabs").children];
    const next = tabs[(tabs.findIndex(tab => tab.dataset.prepTab === prep.tab) + step + tabs.length) % tabs.length];
    prep.tab = next.dataset.prepTab;
    render();
    $("#prep-tab-" + prep.tab).focus();
  });
  $("#prepBody").addEventListener("change", event => {
    const field = event.target;
    if (ui.busy) return;
    const {config} = ui.result.state;
    if (field.dataset.ready) setReadiness(field.dataset.role, field.dataset.ready, field.value);
    else if (field.dataset.roster) {
      const roster = structuredClone(config.roster || {team: {}, opponent: {}});
      const name = field.value.trim();
      // The browser can report the same edit again when the field loses focus.
      if (name && name === roster[field.dataset.roster][field.dataset.role]) return;
      roster[field.dataset.roster][field.dataset.role] = name;
      save({roster}, name ? "Lineup saved." : "Back to the official lineup.");
    } else if (field.hasAttribute("data-planned")) {
      const typed = field.value.trim();
      field.value = ""; // The champion moves into the list, so the browser's later change event has nothing to add.
      if (!typed) return;
      const id = champion(typed);
      if (!id) showNotice("Choose a champion from the list.");
      else if (config.plannedPicks.includes(id)) showNotice(champName(id) + " is already protected.");
      else protectPicks([...config.plannedPicks, id], "Protecting " + champName(id) + ".");
    } else if (field.hasAttribute("data-note-plan")) saveNotes(notes => { notes.plan = field.value; });
    else if (field.dataset.note) saveNotes(notes => { notes.champions[field.dataset.note] = field.value; });
  });
  $("#prepBody").addEventListener("click", event => {
    const {plannedPicks} = ui.result.state.config;
    const move = event.target.closest("[data-planned-up]");
    const drop = event.target.closest("[data-planned-remove]");
    if (move && !ui.busy) {
      const id = move.dataset.plannedUp;
      const order = plannedPicks.filter(cid => cid !== id);
      order.splice(plannedPicks.indexOf(id) - 1, 0, id);
      return protectPicks(order, champName(id) + " moved up.");
    }
    if (drop && !ui.busy) {
      const id = drop.dataset.plannedRemove;
      return protectPicks(plannedPicks.filter(cid => cid !== id), champName(id) + " is no longer protected.");
    }
    const remove = event.target.closest("[data-note-remove]");
    if (remove && !ui.busy) saveNotes(notes => { delete notes.champions[remove.dataset.noteRemove]; });
  });
  $("#prepBody").addEventListener("submit", event => {
    event.preventDefault();
    const form = event.target;
    if (ui.busy) return;
    const id = champion(form.elements.champion.value);
    if (!id) return showNotice("Choose a champion from the list.");
    if (form.hasAttribute("data-note-form")) {
      const text = form.elements.text.value.trim();
      if (!text) return showNotice("Write the note first.");
      saveNotes(notes => { notes.champions[id] = text; });
    } else setReadiness(form.dataset.role, id, "ready");
  });
}

