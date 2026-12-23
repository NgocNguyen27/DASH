import {$, ui, champName, escapeHtml as esc, portrait, roleIcon, signedPoints, titleCase} from "./shared.mjs";

let tab = 0, left = 0, right = 1;
const roleOrder = ["Top", "Jungle", "Mid", "Bot", "Support"];
const name = id => esc(champName(id));
const face = id => `<span class="rec-portrait">${portrait(id)}</span>`;
const note = text => text ? `<p class="coach-note">${esc(text)}</p>` : "";
const risk = text => text ? `<p class="coach-risk">${esc(text)}</p>` : "";
const sample = ([n, total]) => total ? n + "/" + total : "no sample";
const label = move => titleCase(move.side) + " " + move.kind + " " + champName(move.id);
const assuming = moves => moves.length ? note("Assumes " + moves.map(label).join(" → ")) : "";
// Candidate tabs share the game plan's tab design. `key` names the data attribute that carries the row index.
const tabs = (label, rows, active, key) => `<div class="plan-tabs coach-tabs" role="tablist" aria-label="${esc(label)}">`
  + rows.map((row, i) => `<button type="button" role="tab" data-${key}="${i}" aria-selected="${i === active}"`
    + ` aria-controls="coachBody" tabindex="${i === active ? 0 : -1}">${face(row.id)}${name(row.id)}</button>`).join("")
  + "</div>";

export function renderCoaching() {
  const analysis = ui.result.analysis;
  const ready = Boolean(analysis && !ui.busy);
  for (const control of $("#draftTools").querySelectorAll("button")) control.disabled = !ready;
  const compare = $("#draftTools [data-tool='1']");
  const compareLabel = analysis?.nextUs?.kind === "ban" ? "Compare bans" : "Compare";
  compare.setAttribute("aria-label", compareLabel);
  compare.querySelector(".dock-label").textContent = compareLabel;
  if (ready) {
    left = 0;
    right = 1;
    if ($("#coachDialog").open) refresh();
  } else if ($("#coachDialog").open) $("#coachDialog").close();

}

function flyoutState(state) {
  return (state.open ? " open" : "") + (state.pinned ? ' data-pinned="true"' : "");
}

export function teamComposition(key, picks, state) {
  const index = key === "team" ? 0 : 1;
  const plan = ui.result.analysis?.livePlans?.[index];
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
    <summary aria-label="${label} · ${esc(summary)}"><span class="composition-icon" aria-hidden="true"></span>${esc(summary)}</summary>
    <section class="card team-flyout-panel composition-flyout" aria-label="${label}">
      <h3>${label}</h3>
      ${note(plan?.title ? plan.title + " · " + plan.execution + " execution difficulty" : summary)}
      ${plan?.title ? `<h4>Strengths</h4>` + (plan.strengths.length
        ? `<ul class="composition-strengths">${plan.strengths.map(text => `<li>${esc(text)}</li>`).join("")}</ul>`
        : note("No clear strength in the locked picks yet.")) : ""}
      ${plan?.risks?.length ? (index ? "<h4>Main risk, from their side</h4>" : "<h4>Main risk</h4>") + risk(plan.risks[0]) : ""}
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
    <summary class="team-pool-button" aria-label="${esc(title)}"><span class="team-pool-icon" aria-hidden="true"></span></summary>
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

// A branch tree: the main line runs across the top and every alternative forks off below it at the
// first move where it differs, with connector lines back to the main line.
function branches(rows) {
  const row = rows[left];
  if (!row.branches?.length) return note("No projected line for this option.");
  const main = row.branches[0].moves;
  const width = Math.max(...row.branches.map(line => line.moves.length));
  const lines = row.branches.map((line, i) => {
    const first = i ? line.moves.findIndex((move, j) => main[j]?.id !== move.id) : 0;
    return {...line, from: first < 0 ? line.moves.length : first, index: i};
  });
  // Vertical connector halves per cell: top and bottom of the left edge.
  const top = lines.map(() => Array(width).fill(false));
  const bottom = lines.map(() => Array(width).fill(false));
  for (const line of lines.slice(1)) {
    if (line.from >= line.moves.length || line.from === 0) continue;
    bottom[0][line.from] = true;
    for (let r = 1; r < line.index; r++) top[r][line.from] = bottom[r][line.from] = true;
    top[line.index][line.from] = true;
  }
  const labelOf = line => line.package ? "Package" : line.index === 0 ? "Main line"
    : line.from >= line.moves.length ? "Same line" : "Fork at " + (line.from + 1);
  const header = '<div class="bt-label"></div>' + Array.from({length: width}, (_, c) => {
    const move = (lines.find(line => line.moves[c]) || lines[0]).moves[c];
    return '<div class="bt-head"><span>' + (c + 1) + '</span>' + (move ? esc(titleCase(move.side)) + " " + esc(move.kind) : "") + "</div>";
  }).join("");
  const body = lines.map(line => {
    const cells = Array.from({length: width}, (_, c) => {
      const move = line.moves[c];
      const shown = move && c >= line.from;
      const v = top[line.index][c] && bottom[line.index][c] ? "full" : top[line.index][c] ? "top" : bottom[line.index][c] ? "bottom" : "";
      // A fork starts at the vertical line on this cell's edge; later moves link back to the previous chip.
      const fork = shown && line.index > 0 && c === line.from && Boolean(v);
      const linked = shown && c > line.from;
      const chip = shown ? '<span class="bt-chip ' + (move.side === "blue" ? "blue" : "red")
        + (line.index && c >= line.from ? " changed" : "") + '" title="' + esc(label(move)) + '">' + face(move.id)
        + '<span class="bt-name">' + name(move.id) + '</span></span>' : "";
      return '<div class="bt-cell">' + (v ? '<i class="bt-v ' + v + '"></i>' : "")
        + (fork ? '<i class="bt-h fork"></i>' : linked ? '<i class="bt-h"></i>' : "") + chip + "</div>";
    }).join("");
    return '<div class="bt-label' + (line.worst ? " worst" : line.package ? " package" : line.index ? "" : " main") + '">'
      + esc(labelOf(line)) + (line.worst ? '<small>Worst reply</small>' : "") + "</div>" + cells;
  }).join("");
  const plans = lines.map(line => '<tr><th scope="row">' + esc(labelOf(line)) + (line.worst ? " · worst reply" : "") + "</th><td>"
    + esc(line.ours?.plan || "—") + "</td><td>" + esc(line.theirs?.plan || "—") + "</td></tr>").join("");
  return `${assuming(row.projectedBefore)}
    ${row.explorationPackage ? note("Package preview · " + champName(row.id) +
      (row.explorationPackage.adjacent ? " then " : " → opposing picks → ") +
      champName(row.explorationPackage.partner) + ". This preview does not change recommendation scores.") : ""}
    ${main.length > 1 ? "" : note("No further moves projected in this rotation.")}
    <div class="branch-tree-wrap"><div class="branch-tree" data-columns="${width}">${header}${body}</div></div>
    <table class="branch-plans"><thead><tr><th scope="col">Line</th><th scope="col">Our projected plan</th><th scope="col">Their projected plan</th></tr></thead>
    <tbody>${plans}</tbody></table>`;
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
    const cost = config.plannedPicks.includes(row.id) ? "Removes a pick we want to protect." :
      Object.values(config.readiness || {}).some(marked => marked[row.id] === "ready") ? "Removes a pick we marked ready." : "";
    return `<article>${tabs(i ? "Second option" : "First option", rows, index, i ? "right" : "left")}
      <h3>Draft score change</h3><strong>${row.draftDelta == null ? "Unavailable" : signedPoints(row.draftDelta)}</strong>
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
  const compare = tab === 1;
  $("#coachTitle").textContent = compare ? (ui.result.analysis.nextUs?.kind === "ban" ? "Compare bans" : "Compare options") : "Branches";
  $("#coachSubtitle").textContent = compare ? "Two options side by side, with the first opposing reply and projected plans."
    : "Projected continuations after each of our options. Forks show where a line leaves the main line.";
  const nav = $("#coachNav");
  nav.innerHTML = compare || rows.length < 2 ? "" : tabs("Our options", rows, left, "root");
  nav.hidden = !nav.innerHTML;
  $("#coachBody").innerHTML = !rows.length ? note("No more ranked actions for our team.") : compare ? comparison(rows) : branches(rows);
  // The tree is a grid with one column per projected move.
  const tree = $("#coachBody .branch-tree");
  if (tree) tree.style.setProperty("--columns", tree.dataset.columns);
}

export function bindCoaching() {
  const dialog = $("#coachDialog");
  function click(event) {
    const target = event.target.closest("[data-tool], [data-root], [data-left], [data-right]");
    if (!target || target.disabled || !ui.result?.analysis) return;
    const {tool, root} = target.dataset;
    if (tool != null) tab = Number(tool);
    if (root != null) {
      if (right === Number(root)) right = left;
      left = Number(root);
    }
    // Choosing the other column's option swaps the two.
    let side = "";
    if (target.dataset.left != null) {
      const next = Number(target.dataset.left);
      [left, right] = [next, next === right ? left : right];
      side = "left";
    } else if (target.dataset.right != null) {
      const next = Number(target.dataset.right);
      [left, right] = [next === left ? right : left, next];
      side = "right";
    }
    refresh();
    if (!dialog.open) dialog.showModal();
    const key = root != null ? "root" : side;
    if (key) dialog.querySelector(`[data-${key}][aria-selected=true]`)?.focus();
  }
  $("#draftTools").addEventListener("click",click);
  dialog.addEventListener("click",click);
  dialog.addEventListener("keydown", event => {
    const current = event.target.closest(".coach-tabs [role=tab]");
    if (!current) return;
    const all = [...current.parentElement.querySelectorAll("[role=tab]")];
    const index = all.indexOf(current);
    const next = {ArrowRight: (index + 1) % all.length, ArrowLeft: (index - 1 + all.length) % all.length,
      Home: 0, End: all.length - 1}[event.key];
    if (next == null) return;
    event.preventDefault();
    all[next].click();
  });
  for (const selector of ["#ourTeam", "#opponentTeam"]) bindTeamFlyouts($(selector));
}

const flyoutMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

function setFlyout(flyout, open, pinned = false) {
  if (open) {
    for (const other of document.querySelectorAll(".team-flyout[open]")) {
      if (other !== flyout) setFlyout(other, false);
    }
  }
  const opening = open && !flyout.open;
  flyout.open = open;
  flyout.toggleAttribute("data-pinned", open && pinned);
  if (!open) return;
  positionFlyout(flyout);
  if (!opening || flyoutMotion.matches) return;
  const panel = flyout.querySelector(".team-flyout-panel");
  const from = {left: "translateX(-16px)", right: "translateX(16px)"}[panel.dataset.from] || "translateY(8px)";
  panel.animate([{opacity: 0, transform: from + " scale(.98)", filter: "blur(4px)"},
    {opacity: 1, transform: "none", filter: "blur(0)"}], {duration: 300, easing: "cubic-bezier(.22,1,.36,1)"});
}

// Team popups open toward the middle of the board. Beside the Draft score box, ours lines up with
// its left edge and the opponent's with its right edge, both at its top. Stacked layouts open
// below (or above) the trigger instead.
function positionFlyout(flyout) {
  const team = flyout.closest(".team");
  const panel = flyout.querySelector(".team-flyout-panel");
  const teamRect = team.getBoundingClientRect();
  const edge = $("#draftScore").getBoundingClientRect();
  const ours = team.id === "ourTeam";
  const viewport = document.documentElement.clientWidth;
  const header = $("#appHeader").getBoundingClientRect().bottom;
  const beside = edge.width > 0 && (ours ? edge.left >= teamRect.right - 1 : edge.right <= teamRect.left + 1);
  team.style.setProperty("--fly-max-width", (beside ? edge.width : viewport - 24) + "px");
  const width = panel.offsetWidth;
  let left, top;
  if (beside) {
    left = ours ? edge.left : edge.right - width;
    top = Math.max(edge.top, header + 8);
  } else {
    const trigger = flyout.querySelector("summary").getBoundingClientRect();
    left = (viewport - width) / 2;
    top = window.innerHeight - trigger.bottom < 200
      ? Math.max(header + 8, trigger.top - panel.offsetHeight - 6) : trigger.bottom + 6;
  }
  left = Math.min(Math.max(8, left), viewport - width - 8);
  team.style.setProperty("--fly-left", left - teamRect.left - team.clientLeft + "px");
  team.style.setProperty("--fly-top", top - teamRect.top - team.clientTop + "px");
  team.style.setProperty("--fly-max-height", Math.max(140, window.innerHeight - top - 12) + "px");
  panel.dataset.from = beside ? (ours ? "left" : "right") : "below";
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
      const kind = flyout.classList.contains("team-pool") ? ".team-pool" : ".team-composition";
      flyoutClose = window.setTimeout(() => {
        // A re-render may have replaced the popup since the pointer left; close the one on the page now.
        const current = flyout.isConnected ? flyout : panel.querySelector(".team-flyout" + kind);
        if (current && !current.matches(":hover") && !current.hasAttribute("data-pinned")) setFlyout(current, false);
      }, kind === ".team-pool" ? 300 : 0);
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
// Close every team popup, pinned or not (for example before the guided tour starts).
export function closeTeamFlyouts() {
  window.clearTimeout(flyoutClose);
  for (const flyout of document.querySelectorAll(".team-flyout[open], .team-flyout[data-pinned]")) setFlyout(flyout, false);
}

window.addEventListener("resize", () => {
  const open = document.querySelector(".team-flyout[open]");
  if (open) positionFlyout(open);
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
