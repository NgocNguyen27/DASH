import {$, ui, champName, escapeHtml as esc, portrait, signedPoints, titleCase} from "./shared.mjs";

const tabs = ["Branches", "Compare", "Player pools", "Composition"];
let tab = 0, left = 0, right = 1, branch = 0, team = "opponent", available = false;
const name = id => esc(champName(id));
const face = id => `<span class="rec-portrait">${portrait(id)}</span>`;
const note = text => text ? `<p class="coach-note">${esc(text)}</p>` : "";
const risk = text => text ? `<p class="coach-risk">${esc(text)}</p>` : "";
const sample = ([n, total]) => total ? n + "/" + total : "no sample";
const label = move => titleCase(move.side) + " " + move.kind + " " + champName(move.id);
const assuming = moves => moves.length ? note("Assumes " + moves.map(label).join(" → ")) : "";
const button = (key, value, text, active) => `<button type="button" data-${key}="${value}"
  ${active == null ? "" : 'aria-pressed="' + active + '"'}>${esc(text)}</button>`;

function navigation(active) {
  return tabs.map((text, i) => button("tool", i,
    i === 1 && ui.result.analysis.nextUs?.kind === "ban" ? "Compare bans" : text,
    active == null ? null : i === active)).join("");
}

export function renderCoaching() {
  left = branch = 0;
  right = 1;
  const {analysis, state: {config}} = ui.result;
  $("#coachOverview").innerHTML = `<nav aria-label="Explore draft">${navigation()}</nav>
    ${analysis.livePlans.map((plan, i) => `<div class="coach-live">
      <b>${esc(i ? config.opponent : config.team)}</b>
      ${plan.title ? `<span>${esc(plan.title)} · ${esc(plan.execution)} difficulty</span>`
        : `<span>Forming · ${plan.locks}/5 picks</span>`}</div>
      ${plan.risks?.length ? risk(plan.risks[0]) : ""}`).join("")}
    ${analysis.livePlans.some(p => p.title) && analysis.livePlans.some(p => p.locks < 5) ? note("Provisional · Locked picks only") : ""}`;
  if ($("#coachDialog").open) refresh();
}

function read(title, plan) {
  return `<article><h3>${esc(title)}</h3>${plan ? `<strong>${esc(plan.plan)}</strong>
    ${note(plan.strength)}${risk(plan.risk)}` : note("Waiting for a second pick.")}</article>`;
}

function branches(rows) {
  const row = rows[left];
  const main = row.branches[0].moves;
  const path = row.branches[branch];
  return `<h3>Our next ${row.kind}</h3><nav>${rows.map((r,i) =>
    button("root", i, champName(r.id), i === left)).join("")}</nav>
    ${assuming(row.projectedBefore)}
    ${row.explorationPackage ? note("Package preview · " + champName(row.id) +
      (row.explorationPackage.adjacent ? " then " : " → opposing picks → ") +
      champName(row.explorationPackage.partner) + ". This preview does not change recommendation scores.") : ""}
    ${main.length > 1 ? note("Choose a continuation from the draft search. Each alternative starts at the first changed move.") :
      note("No further moves projected in this rotation.")}
    <nav>${row.branches.map(({moves, worst, package: preview}, i) => {
      const first = moves.findIndex((m,j) => main[j].id !== m.id);
      const title = preview ? "Package" : i ? "#" + (first + 1) + " " + label(moves[first]) : "Main line";
      return button("line", i, worst ? title + " · Worst reply" : title, branch === i);
    }).join("")}</nav>
    <ol class="coach-line">${path.moves.map((m,i) =>
      `<li class="${m.side === "blue" ? "blue" : "red"} ${main[i].id === m.id ? "" : "changed"}">
        ${face(m.id)}<div><small>${i+1} · ${esc(m.side)} ${esc(m.kind)}</small><br><b>${name(m.id)}</b></div></li>`).join("")}</ol>
    <div class="coach-pair">${read("Our projected plan",path.ours)}${read("Their projected plan",path.theirs)}</div>
    ${button("tool",1,"Compare with another option")}`;
}

function select(rows, index, key) {
  return `<select aria-label="${key} candidate" data-choice="${key}">${rows.map((r,i) =>
    `<option value="${i}" ${index === i ? "selected" : ""}>${name(r.id)}</option>`).join("")}</select>`;
}

function playerUsage(key, id) {
  const players = ui.result.playerPools[key] || [];
  const best = players.filter(p => p.counts[id]).sort((a,b) => b.counts[id] - a.counts[id])[0];
  return best ? note((key === "team" ? "Our " : "Their ") + (best.name || "player") +
    " · " + best.counts[id] + "/" + Object.values(best.counts).reduce((a,b) => a+b,0) + " games on " + champName(id)) : "";
}

function replacements(row) {
  const player = ui.result.playerPools.opponent?.find(p => p.role && p.role === row.banRole);
  const usage = id => player?.counts[id] || 0;
  return [...row.replacements].sort((a,b) => usage(b.id) - usage(a.id) || b.count - a.count)
    .slice(0,3).map(r => note(champName(r.id) + " · " + r.role + " · Team " + r.count +
      (player ? " · " + (player.name || "Player") + " " + usage(r.id) : ""))).join("") ||
    note("No sampled alternative for the same open role.");
}

function comparison(rows) {
  if (rows.length < 2) return note("Two ranked options are needed for comparison.");
  const config = ui.result.state.config;
  const ban = rows[left].kind === "ban";
  return assuming(rows[left].projectedBefore) + `<div class="coach-pair">${[left,right].map((index,i) => {
    const row = rows[index], other = rows[i ? left : right];
    const {moves,ours,theirs} = row.branches[0];
    const reply = moves.find(m => m.side !== config.side);
    const cost = config.plannedPick === row.id ? "Removes our planned pick." :
      config.comfort.includes(row.id) ? "Removes one of our comfort picks." : "";
    return `<article><div class="coach-choice">${face(row.id)}${select(rows,index,i ? "right" : "left")}</div>
      <h3>Draft edge change</h3><strong>${row.draftDelta == null ? "Unavailable" : signedPoints(row.draftDelta)}</strong>
      ${note("Ranking " + signedPoints(row.rankScore,2))}
      <h3>${esc(row.banRole || row.primaryLane || "Flex")} · Team pick history</h3>${note("Us " + sample(row.usage[0]) + " · Them " + sample(row.usage[1]))}
      ${ban ? `${playerUsage("opponent",row.id)}<h3>Ban cost</h3>${playerUsage("team",row.id)}${risk(cost)}
        ${note("Leaves " + champName(other.id) + " open (" + sample(other.usage[1]) + " opponent picks).")}
        <h3>Possible replacements</h3>${replacements(row)}` : playerUsage("team",row.id)}
      <h3>Strategic value</h3>${note(row.reasons.join(" "))}
      <h3>First opposing move</h3>${note(reply ? label(reply) : "Outside this rotation.")}
      ${read("Our projected plan",ours)}${read("Their projected plan",theirs)}</article>`;
  }).join("")}</div>${note(ban ? "Replacements fit the inferred role. Sorted by that player’s appearances when known, then team picks. Team and player counts cover all roles and different samples." :
    "Plans use the main projected line for each pick.")}`;
}

function pools() {
  const {state: {config}, playerPools, blocked} = ui.result;
  const roster = playerPools[team] || [];
  return `<nav>${["team","opponent"].map(key => button("team",key,config[key],key === team)).join("")}</nav>
    ${roster.length ? `<label><input type="checkbox" id="coachAvailable" ${available ? "checked" : ""}> Available only</label>
      ${note("Last observed lineup" + (roster[0].day ? " · " + roster[0].day : "") +
        " · Roles inferred · Up to 45 games per player across teams. Counts show appearances, not proficiency.")}
      ${roster.map((player,i) => {
        const entries = Object.entries(player.counts).sort((a,b) => b[1]-a[1]);
        const open = entries.filter(([id]) => !blocked[id] && ui.catalog.has(id));
        return `<article><h3>${esc(player.name || "Player " + (i+1))} · ${esc(player.role || "Role uncertain")}</h3>
          ${note(entries.reduce((sum,[,n]) => sum+n,0) + " games · " + open.length + "/" + entries.length + " champions open")}
          <div class="coach-pool">${(available ? open : entries).map(([id,n]) => {
            const reason = blocked[id] || (!ui.catalog.has(id) && "Outside catalog");
            return `<span class="${reason ? "closed" : ""}">${face(id)}<span>${name(id)} ×${n}
              ${reason ? "<small>" + esc(reason) + "</small>" : ""}</span></span>`;
          }).join("") || note("No available champions in this sample.")}</div></article>`;
      }).join("")}` : note(config.source === "grid" ? "No GRID lineup available for this team." : "Player scouting requires GRID match data.")}`;
}

function composition() {
  const {analysis, state: {config}} = ui.result;
  return note("Based on locked picks. Plans and role assignments can change as the draft develops.") +
    `<div class="coach-pair">${analysis.livePlans.map((p,i) =>
      `<article><h3>${esc(i ? config.opponent : config.team)} · ${p.locks}/5</h3>
        ${p.title ? `<strong>${esc(p.title)}</strong>${note(p.execution + " execution difficulty")}
          ${p.strengths.map(note).join("")}<h3>First call</h3>${note(p.plan)}
          <h3>If the setup fails</h3>${note(p.fallback)}
          ${p.risks.length ? "<h3>Execution risks</h3>" + p.risks.map(risk).join("") : ""}
          ${analysis.livePlans[1-i].title ? "<h3>How to respond</h3>" + note(p.watch) : ""}`
          : note("A plan forms after two picks.")}</article>`).join("")}</div>`;
}

function refresh() {
  const rows = ui.result.analysis.recommendations;
  $("#coachNav").innerHTML = navigation(tab);
  $("#coachBody").innerHTML = tab === 3 ? composition() : tab === 2 ? pools() :
    !rows.length ? note("No more ranked actions for our team.") : tab === 1 ? comparison(rows) : branches(rows);
}

export function bindCoaching() {
  const dialog = $("#coachDialog");
  function click(event) {
    const target = event.target.closest("button");
    if (!target || target.classList.contains("close-dialog")) return;
    const {tool, root, line, team: selected} = target.dataset;
    if (tool != null) tab = Number(tool);
    if (selected) team = selected;
    if (line != null) branch = Number(line);
    if (root != null) {
      if (right === Number(root)) right = left;
      left = Number(root);
      branch = 0;
    }
    refresh();
    if (!dialog.open) dialog.showModal();
    dialog.querySelector("button[aria-pressed=true]" + (tool != null ? "[data-tool]" :
      root != null ? "[data-root]" : line != null ? "[data-line]" : "[data-team]"))?.focus();
  }
  $("#coachOverview").addEventListener("click",click);
  dialog.addEventListener("click",click);
  dialog.addEventListener("change",event => {
    const key = event.target.dataset.choice;
    const next = Number(event.target.value);
    if (key === "left") [left,right] = [next, next === right ? left : right];
    if (key === "right") [left,right] = [next === left ? right : left, next];
    if (!key) available = event.target.checked;
    branch = 0;
    refresh();
    $(key ? '[data-choice="' + key + '"]' : "#coachAvailable").focus();
  });
}
