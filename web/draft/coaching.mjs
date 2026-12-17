import {$, ui, champName, escapeHtml as esc, portrait, roleIcon, signedPoints, titleCase} from "./shared.mjs";

const tabs = ["Branches", "Compare"];
let tab = 0, left = 0, right = 1, branch = 0;
const roleOrder = ["Top", "Jungle", "Mid", "Bot", "Support"];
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
  const analysis = ui.result.analysis;
  const ready = Boolean(analysis && !ui.busy);
  for (const control of $("#draftTools").querySelectorAll("button")) control.disabled = !ready;
  const compare = $("#draftTools [data-tool='1']");
  const compareLabel = analysis?.nextUs?.kind === "ban" ? "Compare bans" : "Compare";
  compare.setAttribute("aria-label", compareLabel);
  compare.querySelector(".dock-label").textContent = compareLabel;
  if (ready) {
    left = branch = 0;
    right = 1;
    if ($("#coachDialog").open) refresh();
  } else if ($("#coachDialog").open) $("#coachDialog").close();

}

function flyoutState(state) {
  return (state.open ? " open" : "") + (state.pinned ? ' data-pinned="true"' : "");
}

export function teamComposition(key, picks, state) {
  const index = key === "team" ? 0 : 1;
  const plan = ui.result.analysis?.livePlans[index];
  const label = picks.length < 5 ? "Provisional composition" : "Locked composition";
  const summary = plan?.title || (picks.length < 2 ? "Forming · " + picks.length + "/5 picks" : "Assessing locked picks…");
  const traits = new Set(picks.flatMap(id => ui.catalog.get(id)?.composition || []));
  const checklist = (ui.initial?.compositionTraits || []).map(trait => {
    const covered = traits.has(trait);
    return `<li class="${covered ? "covered" : "missing"}"><span class="checkmark" aria-hidden="true">${covered ? "✓" : "○"}</span>
      <span>${esc(trait)}</span><span class="check-status">${covered ? "Covered" : "Missing"}</span></li>`;
  }).join("");
  const openRoles = index === 0 ? ui.result.analysis?.openRoles : null;
  return `<details class="team-flyout team-composition"${flyoutState(state)}>
    <summary title="${label}"><span class="composition-icon" aria-hidden="true"></span>${esc(summary)}</summary>
    <section class="card team-flyout-panel composition-flyout" aria-label="${label}">
      <h3>${label}</h3>
      ${note(plan?.title ? plan.title + " · " + plan.execution + " execution difficulty" : summary)}
      ${plan?.strengths?.length ? note(plan.strengths[0]) : ""}
      ${plan?.risks?.length ? risk(plan.risks[0]) : ""}
      <h4>Composition checklist</h4><ul class="composition-checklist">${checklist}</ul>
      ${openRoles ? note(openRoles.length ? "Open roles · " + openRoles.join(", ") : "All five roles covered.") : ""}
    </section>
  </details>`;
}

function playerChampion(id, games, record, blocked) {
  const reason = blocked[id] || (!ui.catalog.has(id) ? "Outside catalog" : "");
  const result = record ? record.join("/") : games;
  const detail = champName(id) + " · " + (record ? record[0] + " wins in " + record[1] + " games with known results"
    + (games > record[1] ? " · " + games + " total appearances" : "") : games + " appearances · Win record unavailable")
    + (reason ? " · " + reason : "");
  return `<li class="${reason ? "closed" : ""}" title="${esc(detail)}" aria-label="${esc(detail)}">
    ${face(id)}<span class="player-record">${result}</span></li>`;
}

export function teamPlayerPool(key, team, state) {
  const {playerPools, blocked, state: {config}} = ui.result;
  const roster = playerPools?.[key] || [];
  const rank = role => roleOrder.includes(role) ? roleOrder.indexOf(role) : roleOrder.length;
  const players = [...roster].sort((a, b) => rank(a.role) - rank(b.role));
  const title = team + " player pool";
  const message = config.source !== "grid" ? "Player scouting requires GRID match data."
    : playerPools ? "No GRID lineup available for this team." : "Player history loads with draft analysis.";
  const rows = players.map(player => {
    const label = (player.name || "Player") + " · " + (player.role || "Role uncertain");
    const entries = Object.entries(player.counts).sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0]));
    const position = roleOrder.includes(player.role) ? roleIcon(player.role, player.role) : "?";
    return `<div class="pool-player"><div class="pool-position" aria-label="${esc(label)}" title="${esc(label)}">
      ${position}<span>${esc(player.name || "—")}</span></div>
      <ul class="player-champions">${entries.map(([id, games]) => playerChampion(id, games, player.records?.[id], blocked)).join("")}</ul>
    </div>`;
  }).join("");
  return `<details class="team-flyout team-pool"${flyoutState(state)}>
    <summary class="team-pool-button" aria-label="${esc(title)}" title="${esc(title)}"><span class="team-pool-icon" aria-hidden="true"></span></summary>
    <section class="card team-flyout-panel player-pool-flyout" aria-label="${esc(title)}">
      <h3>${esc(title)}</h3>
      ${players.length ? note("Wins/games with known results · Single number shows appearances") + rows : note(message)}
    </section>
  </details>`;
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

function refresh() {
  const rows = ui.result.analysis.recommendations;
  $("#coachNav").innerHTML = navigation(tab);
  $("#coachBody").innerHTML = !rows.length ? note("No more ranked actions for our team.") : tab === 1 ? comparison(rows) : branches(rows);
}

export function bindCoaching() {
  const dialog = $("#coachDialog");
  function click(event) {
    const target = event.target.closest("[data-tool], [data-root], [data-line]");
    if (!target || target.disabled || !ui.result.analysis) return;
    const {tool, root, line} = target.dataset;
    if (tool != null) tab = Number(tool);
    if (line != null) branch = Number(line);
    if (root != null) {
      if (right === Number(root)) right = left;
      left = Number(root);
      branch = 0;
    }
    refresh();
    if (!dialog.open) dialog.showModal();
    dialog.querySelector("button[aria-pressed=true]" + (tool != null ? "[data-tool]" :
      root != null ? "[data-root]" : "[data-line]"))?.focus();
  }
  $("#draftTools").addEventListener("click",click);
  dialog.addEventListener("click",click);
  dialog.addEventListener("change",event => {
    const key = event.target.dataset.choice;
    if (!key) return;
    const next = Number(event.target.value);
    if (key === "left") [left,right] = [next, next === right ? left : right];
    if (key === "right") [left,right] = [next === left ? right : left, next];
    branch = 0;
    refresh();
    $('[data-choice="' + key + '"]').focus();
  });
  for (const selector of ["#ourTeam", "#opponentTeam"]) bindTeamFlyouts($(selector));
}

function setFlyout(flyout, open, pinned = false) {
  if (open) {
    for (const other of document.querySelectorAll(".team-flyout[open]")) {
      if (other !== flyout) setFlyout(other, false);
    }
  }
  flyout.open = open;
  flyout.toggleAttribute("data-pinned", open && pinned);
  if (open && flyout.classList.contains("team-pool")) positionPlayerPool(flyout);
}

function positionPlayerPool(flyout) {
  const team = flyout.closest(".team");
  const panel = flyout.querySelector(".player-pool-flyout");
  const trigger = flyout.querySelector("summary").getBoundingClientRect();
  const teamRect = team.getBoundingClientRect();
  const left = (document.documentElement.clientWidth - panel.offsetWidth) / 2;
  team.style.setProperty("--pool-left", (left - teamRect.left - team.clientLeft) + "px");
  const below = window.innerHeight - trigger.bottom - 8;
  const above = trigger.top - $("#appHeader").getBoundingClientRect().bottom - 8;
  const aboveTrigger = below < 135 && above > below;
  team.style.setProperty("--pool-max-height", Math.max(64, aboveTrigger ? above : below) + "px");
  const anchor = aboveTrigger ? trigger.top - panel.offsetHeight : trigger.bottom;
  team.style.setProperty("--pool-top", (anchor - teamRect.top - team.clientTop) + "px");
}

let flyoutClose;
function bindTeamFlyouts(panel) {
  panel.addEventListener("pointerover", event => {
    const flyout = event.target.closest(".team-flyout");
    if (event.pointerType === "mouse" && flyout && !flyout.contains(event.relatedTarget)) {
      window.clearTimeout(flyoutClose);
      if (!flyout.open) setFlyout(flyout, true);
    }
  });
  panel.addEventListener("pointerout", event => {
    const flyout = event.target.closest(".team-flyout");
    if (event.pointerType === "mouse" && flyout && !flyout.contains(event.relatedTarget) && !flyout.hasAttribute("data-pinned")) {
      window.clearTimeout(flyoutClose);
      flyoutClose = window.setTimeout(() => {
        if (!flyout.matches(":hover") && !flyout.hasAttribute("data-pinned")) setFlyout(flyout, false);
      }, flyout.classList.contains("team-pool") ? 300 : 0);
    }
  });
  panel.addEventListener("click", event => {
    const summary = event.target.closest(".team-flyout > summary");
    if (!summary) return;
    event.preventDefault();
    const flyout = summary.parentElement;
    setFlyout(flyout, !flyout.hasAttribute("data-pinned"), true);
  });
}
window.addEventListener("resize", () => {
  const pool = document.querySelector(".team-pool[open]");
  if (pool) positionPlayerPool(pool);
});
document.addEventListener("pointerdown", event => {
  for (const flyout of document.querySelectorAll(".team-flyout[open]")) {
    if (!flyout.contains(event.target)) setFlyout(flyout, false);
  }
});
document.addEventListener("keydown", event => {
  if (event.key !== "Escape" || document.querySelector("dialog[open]")) return;
  for (const flyout of document.querySelectorAll(".team-flyout[open]")) setFlyout(flyout, false);
});
