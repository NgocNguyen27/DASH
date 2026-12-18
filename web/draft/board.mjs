import {$, champName, escapeHtml, normalize, portrait, roleIcon, teamLogo, titleCase, ui} from "./shared.mjs";
import {teamComposition, teamPlayerPool} from "./coaching.mjs";

function flyoutState(panel, selector) {
  const flyout = panel.querySelector(selector);
  return {open: Boolean(flyout?.open), pinned: Boolean(flyout?.hasAttribute("data-pinned"))};
}

function boardSides() {
  const {state, finished} = ui.result;
  const {side, first} = finished ? state.games.at(-1) : state.config;
  return {ours: side, theirs: side === "blue" ? "red" : "blue", first};
}

function teamName(side) {
  const {config} = ui.result.state;
  return side === boardSides().ours ? config.team : config.opponent;
}

const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
// Last HTML written to each patched part, so unchanged parts are left alone.
const written = new WeakMap();

function fromHTML(html) {
  const template = document.createElement("template");
  template.innerHTML = html.trim();
  return template.content.firstElementChild;
}

// One entry per slot. `base` covers what the slot shows; `lane` covers only the lane badge,
// which can change in place when the analysis arrives.
function slotItems(side, kind) {
  const {state, finished} = ui.result;
  const latest = finished ? state.games.at(-1).actions : state.actions;
  const order = finished ? latest : ui.result.order;
  return order.map((turn,index) => ({turn,index})).filter(item => item.turn.side === side && item.turn.kind === kind)
    .map(({index}, i) => {
      const move = latest[index];
      const current = latest.length === index && ui.result.next;
      const label = move ? champName(move.id) : (titleCase(kind) + " " + (i + 1));
      const face = move?.id ? portrait(move.id) : '<span aria-hidden="true">' + (move ? "–" : i + 1) + "</span>";
      const lane = kind === "pick" && ui.result.analysis?.lanes?.[side]?.[move?.id];
      const laneText = lane?.role
        ? [lane.role + (lane.locked ? " · Locked" : ""), ...lane.flex.map(role => "Flex " + role)].join(" / ")
        : "Lane unresolved";
      const laneBadge = lane?.role
        ? '<strong>' + roleIcon(lane.role, lane.role + (lane.locked ? " · Locked" : ""))
          + (lane.locked ? '<span aria-hidden="true">🔒</span>' : "") + '</strong>'
          + (lane.flex.length ? '<small>' + lane.flex.map(role => roleIcon(role, "Flex " + role)).join("") + '</small>' : "")
        : "Lane ?";
      const laneKey = [laneText, lane?.detail || ""].join("|");
      const laneTag = move?.id && kind === "pick" && ui.result.analysis
        ? '<span class="lane-tag" data-key="' + escapeHtml(laneKey) + '" title="' + escapeHtml(lane?.detail || laneText) + '">'
          + laneBadge + '</span>' : "";
      const caption = move?.id && kind === "pick" ? '<span class="pick-caption"><span class="name">'
        + escapeHtml(label) + '</span>' + laneTag + '</span>' : "";
      const base = [move?.id || "", move ? 1 : 0, current ? 1 : 0, label].join("|");
      const title = lane ? label + " · " + laneText + (lane.detail ? " · " + lane.detail : "") : label;
      const aria = lane ? label + " · " + laneText : label;
      const html = '<div class="slot' + (move?.id ? " filled" : "") + (current ? " current" : "")
        + '" data-turn="' + index + '" data-base="' + escapeHtml(base) + '"' + (current ? ' aria-current="step"' : '')
        + ' title="' + escapeHtml(title) + '" aria-label="' + escapeHtml(aria) + '">' + face + caption + "</div>";
      return {key: String(index), base, laneKey, laneTag, title, aria, html};
    });
}

// Keep slot elements across renders so portraits never reload or flash. Only a slot whose
// content changed is replaced; lane badges update in place and fade in.
function patchSlots(container, items) {
  const existing = [...container.children];
  if (existing.length !== items.length || existing.some((element, i) => element.dataset.turn !== items[i].key)) {
    container.innerHTML = items.map(item => item.html).join("");
    return;
  }
  items.forEach((item, i) => {
    const element = existing[i];
    if (element.dataset.base !== item.base) {
      element.replaceWith(fromHTML(item.html));
      return;
    }
    // While the analysis reloads, keep the lane badges we already show instead of blanking them.
    if (!ui.result.analysis) return;
    if (element.title !== item.title) element.title = item.title;
    if (element.getAttribute("aria-label") !== item.aria) element.setAttribute("aria-label", item.aria);
    const caption = element.querySelector(".pick-caption");
    const tag = caption?.querySelector(".lane-tag");
    if (!caption || (tag?.dataset.key || "") === (item.laneTag ? item.laneKey : "")) return;
    tag?.remove();
    if (item.laneTag) {
      const fresh = fromHTML(item.laneTag);
      if (!reducedMotion.matches) fresh.classList.add("is-new");
      caption.append(fresh);
    }
  });
}

// Replace a part only when its HTML changed, easing the new content in.
function patchPart(element, html, animate) {
  if (written.get(element) === html) return;
  const first = !written.has(element);
  written.set(element, html);
  element.innerHTML = html;
  if (!animate || first || reducedMotion.matches) return;
  for (const [index, child] of [...element.children].entries()) {
    child.animate([{opacity: 0, transform: "translateY(4px)", filter: "blur(3px)"},
      {opacity: 1, transform: "none", filter: "blur(0)"}],
      {duration: 380, delay: 40 * index, easing: "cubic-bezier(.22,1,.36,1)", fill: "backwards"});
  }
}

function panelParts(panel) {
  if (panel.dataset.built !== "1") {
    panel.innerHTML = '<div class="team-part" data-part="label"></div><div class="picks" aria-label="Picks"></div>'
      + '<div class="ban-row"><span>BANS</span><div class="bans"></div></div>'
      + '<div class="team-part" data-part="plans"></div><div class="team-part" data-part="composition"></div>';
    panel.dataset.built = "1";
  }
  const part = name => panel.querySelector('[data-part="' + name + '"]');
  return {label: part("label"), picks: panel.querySelector(".picks"), bans: panel.querySelector(".bans"),
    plans: part("plans"), composition: part("composition")};
}

// The turn line names the acting team with its logo and slides the new text in when it changes.
function renderTurnTitle(turn) {
  const title = $("#turnTitle");
  const key = turn.text || turn.side + ":" + turn.kind + ":" + teamName(turn.side);
  if (title.dataset.key === key) return;
  const first = !title.dataset.key;
  title.dataset.key = key;
  title.dataset.side = turn.side || "";
  title.innerHTML = turn.text ? escapeHtml(turn.text)
    : '<span class="turn-team">' + teamLogo(teamName(turn.side)) + '<span class="turn-name">'
      + escapeHtml(teamName(turn.side)) + '</span></span><span class="turn-verb">to ' + escapeHtml(turn.kind) + "</span>";
  if (first || reducedMotion.matches) return;
  title.animate([{opacity: 0, transform: "translateY(8px)", filter: "blur(3px)"},
    {opacity: 1, transform: "none", filter: "blur(0)"}], {duration: 360, easing: "cubic-bezier(.22,1,.36,1)"});
}

// Progress bars keep their elements, so a newly recorded action fills its bar with a sweep.
function renderSteps(order, state, next, finished) {
  const steps = $("#steps");
  const labels = ["First bans", "First picks", "Second bans", "Final picks"];
  const signature = order.map(turn => turn.phase + turn.side + turn.kind).join(",");
  if (steps.dataset.signature !== signature) {
    steps.dataset.signature = signature;
    steps.innerHTML = labels.map((label, index) => '<div class="phase" data-phase="' + (index + 1)
      + '"><div class="phase-label">' + label + '</div><div class="phase-bars">'
      + order.map((turn, i) => ({turn, i})).filter(item => item.turn.phase === index + 1)
        .map(({turn, i}) => '<span class="step ' + turn.side + '" data-step="' + i + '" title="'
          + escapeHtml(teamName(turn.side) + " · " + turn.kind) + '"></span>').join("")
      + "</div></div>").join("");
  }
  for (const phase of steps.children) {
    phase.toggleAttribute("aria-current", next?.phase === Number(phase.dataset.phase));
    if (phase.hasAttribute("aria-current")) phase.setAttribute("aria-current", "step");
  }
  for (const step of steps.querySelectorAll("[data-step]")) {
    const index = Number(step.dataset.step);
    const passed = index < state.actions.length || finished;
    if (passed && !step.classList.contains("passed") && steps.dataset.ready && !reducedMotion.matches) {
      step.classList.add("just-passed");
      step.addEventListener("animationend", () => step.classList.remove("just-passed"), {once: true});
    }
    step.classList.toggle("passed", passed);
    step.classList.toggle("active", index === state.actions.length && Boolean(next));
  }
  steps.dataset.ready = "1";
}

export function renderBoard() {
  const {state, next, order, wins, finished, blocked, choiceTurn} = ui.result;
  const config = state.config;
  const game = state.games.length + (finished ? 0 : 1);
  const sides = boardSides();
  const matchup = config.team + " vs " + config.opponent + " · Best of " + config.format
    + (config.fearless ? " · Full Fearless" : " · Tournament Draft")
    + (config.patch ? " · Tournament patch " + config.patch : "");
  $("#matchup").textContent = matchup;
  $("#matchup").title = matchup;
  popText("#turnPill", "GAME " + game);
  renderTurnTitle(choiceTurn ? {text: "Right of Choice"} : next ? {side: next.side, kind: next.kind}
    : {text: finished ? "Series complete" : "Draft complete"});
  $("#undoButton").disabled = ui.busy || !state.actions.length;
  $("#clearButton").disabled = ui.busy || !state.actions.length;
  $("#skipButton").hidden = next?.kind !== "ban";
  $("#skipButton").disabled = ui.busy;

  $("#steps").hidden = Boolean(choiceTurn);
  renderSteps(order, state, next, finished);

  for (const [selector, side, label] of [
    ["#ourTeam", sides.ours, "Our team"],
    ["#opponentTeam", sides.theirs, "Opponent"],
  ]) {
    const panel = $(selector);
    panel.dataset.side = choiceTurn ? "" : side;
    panel.classList.toggle("is-next", next?.side === side);
    const plans = !choiceTurn && ui.result.analysis?.compPlans?.[side] || [];
    const sideLabel = choiceTurn ? "Side pending" : titleCase(side) + " side" + (sides.first === side ? " · First pick" : "");
    const name = teamName(side);
    const key = selector === "#ourTeam" ? "team" : "opponent";
    const moves = finished ? state.games.at(-1).actions : state.actions;
    const picks = moves.filter(move => move.side === side && move.kind === "pick").map(move => move.id);
    const parts = panelParts(panel);
    patchPart(parts.label, '<div class="team-label"><div class="team-identity">' + teamLogo(name)
      + '<div class="team-name"><span class="side-label">' + sideLabel + '</span><h2 title="'
      + escapeHtml(name) + '">' + escapeHtml(name) + '</h2></div></div><div class="team-meta"><span>'
      + label + '</span>'
      + teamPlayerPool(key, name, flyoutState(panel, ".team-pool")) + '</div></div>', false);
    patchSlots(parts.picks, slotItems(side, "pick"));
    patchSlots(parts.bans, slotItems(side, "ban"));
    // Plans and the composition read the analysis. While it reloads, keep the current reading
    // and crossfade to the new one when it arrives, instead of flashing a placeholder.
    if (ui.result.analysis || choiceTurn || !written.has(parts.composition)) {
      patchPart(parts.plans, plans.length ? '<p class="sample comp-plans">' + escapeHtml(plans.join(" · ")) + '</p>' : "", true);
      patchPart(parts.composition, teamComposition(key, picks, flyoutState(panel, ".team-composition")), true);
    }
  }

  const fearless = Object.entries(blocked).filter(([,reason]) => reason.startsWith("Fearless"));
  $("#fearlessTray").hidden = !fearless.length;
  $("#fearlessTray").innerHTML = "<strong>Fearless locks · " + fearless.length + "</strong>" + fearless
    .map(([cid,reason]) => '<span title="' + escapeHtml(reason) + '">' + escapeHtml(champName(cid)) + "</span>").join("");
  $("#poolHint").textContent = next
    ? "Select a champion to " + next.kind + " for " + teamName(next.side) + "."
    : choiceTurn ? "Complete Right of Choice to start the draft." : "Champion selection is closed for this draft.";
}

// Signature of the last rendered grid (shown champions and their block reasons).
let poolKey = null;
const POOL_EASE = "cubic-bezier(.22,1,.36,1)";

function champHtml(row, reason, disabled) {
  const label = row.name + (reason ? " · " + reason : "");
  return '<button type="button" class="champ" data-champ="' + escapeHtml(row.id) + '" data-reason="' + escapeHtml(reason)
    + '"' + (reason ? " data-blocked" : "") + ' title="' + escapeHtml(label) + '" aria-label="' + escapeHtml(label) + '"'
    + (disabled ? " disabled" : "") + '><span class="portrait">' + portrait(row.id)
    + '</span><span class="caption">' + escapeHtml(row.name) + "</span></button>";
}

// A champion that just became unavailable dips and dims instead of switching state at once.
function markBlocked(button, row, reason, animate) {
  const label = row.name + (reason ? " · " + reason : "");
  const newlyBlocked = reason && !button.dataset.reason;
  button.dataset.reason = reason;
  button.toggleAttribute("data-blocked", Boolean(reason));
  button.title = label;
  button.setAttribute("aria-label", label);
  if (animate && newlyBlocked) {
    button.animate([{transform: "scale(1)", boxShadow: "0 0 0 0 #ffd48500"},
      {transform: "scale(.86)", boxShadow: "0 0 0 2px #ffd485cc", offset: .35},
      {transform: "scale(1)", boxShadow: "0 0 0 0 #ffd48500"}], {duration: 520, easing: POOL_EASE});
  }
}

// Reuse buttons by champion so portraits never reload. With motion on, leaving champions fade out
// where they stand, the rest glide to their new places (FLIP) and new ones pop in.
function reconcilePool(grid, results, blocked, next, animate) {
  const existing = new Map([...grid.querySelectorAll(":scope > [data-champ]")].map(button => [button.dataset.champ, button]));
  const before = new Map();
  if (animate) for (const button of existing.values()) before.set(button, button.getBoundingClientRect());
  const wanted = new Set(results.map(row => row.id));
  const leaving = [...existing].filter(([id]) => !wanted.has(id)).map(([, button]) => button);
  const ordered = results.map(row => {
    const reason = blocked[row.id] || "";
    const disabled = Boolean(reason || !next || ui.busy);
    const button = existing.get(row.id);
    if (!button) {
      const fresh = fromHTML(champHtml(row, reason, disabled));
      fresh.dataset.entering = "1";
      return fresh;
    }
    if (button.dataset.reason !== reason) markBlocked(button, row, reason, animate);
    button.disabled = disabled;
    return button;
  });
  const frame = grid.getBoundingClientRect();
  for (const button of leaving) {
    button.removeAttribute("data-champ");
    button.disabled = true;
    button.classList.add("champ-leaving");
    if (!animate) continue;
    const at = before.get(button);
    Object.assign(button.style, {left: at.left - frame.left - grid.clientLeft + grid.scrollLeft + "px",
      top: at.top - frame.top - grid.clientTop + grid.scrollTop + "px", width: at.width + "px", height: at.height + "px"});
  }
  grid.replaceChildren(...ordered, ...(animate ? leaving : []));
  if (!results.length) grid.insertAdjacentHTML("afterbegin", '<p class="empty">No champions match these filters.</p>');
  if (!animate) return;
  for (const button of leaving) {
    button.animate([{opacity: 1, transform: "scale(1)"}, {opacity: 0, transform: "scale(.6)"}],
      {duration: 220, easing: "cubic-bezier(.4,0,1,1)", fill: "forwards"}).finished.then(() => button.remove(), () => button.remove());
  }
  // A hidden tab does not advance animations, so make sure leaving buttons never linger.
  if (leaving.length) setTimeout(() => leaving.forEach(button => button.remove()), 320);
  let entering = 0;
  for (const button of ordered) {
    if (button.dataset.entering) {
      delete button.dataset.entering;
      button.animate([{opacity: 0, transform: "scale(.7)"}, {opacity: 1, transform: "none"}],
        {duration: 320, delay: 120 + Math.min(entering++, 24) * 12, easing: POOL_EASE, fill: "backwards"});
      continue;
    }
    const from = before.get(button);
    const to = button.getBoundingClientRect();
    const dx = from.left - to.left, dy = from.top - to.top;
    if (Math.abs(dx) > .5 || Math.abs(dy) > .5) {
      button.animate([{transform: "translate(" + dx + "px," + dy + "px)"}, {transform: "none"}],
        {duration: 420, easing: POOL_EASE});
    }
  }
}

export function renderPool() {
  const {blocked, next} = ui.result;
  const query = normalize($("#champSearch").value);
  const trait = $("#compositionFilter").value;
  const results = ui.champions.filter(row => (ui.role === "All" || row.roles.includes(ui.role))
    && (!trait || row.composition.includes(trait))
    && (!query || normalize(row.name).includes(query) || normalize(row.id).includes(query))
    && (!$("#availableOnly").checked || !blocked[row.id]));
  const grid = $("#champGrid");
  // While a move saves, champions are disabled but should not all dim.
  grid.classList.toggle("is-busy", ui.busy);
  const key = results.map(row => row.id + "\u0000" + (blocked[row.id] || "")).join("\u0001");
  if (key === poolKey) {
    // Same champions and reasons: only the busy/turn state can differ, so skip the rebuild.
    for (const button of grid.querySelectorAll("[data-champ]")) {
      button.disabled = Boolean(blocked[button.dataset.champ] || !next || ui.busy);
    }
  } else {
    const animate = poolKey !== null && !reducedMotion.matches;
    poolKey = key;
    reconcilePool(grid, results, blocked, next, animate);
  }
  $("#poolCount").textContent = results.length + " shown · " + ui.champions.length + " in catalog"
    + (ui.patch ? " · Data Dragon " + ui.patch : "");
}

function popText(selector, value) {
  const field = $(selector);
  if (field.textContent === value) return;
  field.textContent = value;
  if (!value || reducedMotion.matches) return;
  field.getAnimations().forEach(animation => animation.cancel());
  field.animate([
    {opacity: .35, transform: "scale(.9)"},
    {opacity: 1, transform: "none"},
  ], {duration: 280, easing: "cubic-bezier(.16,1,.3,1)"});
}

export function renderDraftScore(error = "") {
  const {analysis, state, choiceTurn} = ui.result;
  const score = analysis?.draftScore;
  const panel = $("#draftScore");
  const data = $("#draftScoreData");
  panel.dataset.source = state.config.source;
  const pending = ui.busy || !analysis;
  $("#draftScoreSkeleton").hidden = !pending || !data.hidden || Boolean(error);
  $("#draftScoreStatus").hidden = !error;
  $("#draftScoreStatusText").textContent = error;
  data.setAttribute("aria-busy", String(pending && !error));
  panel.hidden = !pending && (!score || Boolean(choiceTurn));
  if (pending) return;
  data.hidden = panel.hidden;
  if (panel.hidden) return;
  const {team, opponent} = state.config;
  panel.dataset.side = boardSides().ours;
  const phase = score.projected ? "Projected" : "Final draft";
  popText("#draftScorePhase", phase + (score.outlook ? " · GRID model" : " · 100 points"));
  popText("#draftScoreTeam", team);
  popText("#draftScoreOpponent", opponent);
  popText("#draftScoreOurs", score.ours.toFixed(1));
  popText("#draftScoreTheirs", score.opponent.toFixed(1));
  $("#draftScoreBar").setAttribute("aria-label", team + " " + score.ours + ", " + opponent + " " + score.opponent);
  $("#draftScoreFill").style.width = score.ours + "%";
  const favored = score.ours === score.opponent ? "Even draft" : (score.ours > score.opponent ? team : opponent) + " favored";
  const stage = score.projected
    ? (score.fullProjection ? "Uses projected picks and bans for both teams." : "Projection stopped when the legal pool ran out.")
    : "Based on the completed draft.";
  popText("#draftScoreFavored", favored);
  popText("#draftScoreStage", " · " + stage);
  popText("#draftScoreDrivers", score.drivers.map(driver =>
    driver.label + " favors " + (driver.points > 0 ? team : opponent) + " by " + Math.abs(driver.points).toFixed(1)
  ).join(" · "));
  renderMatchOutlook(score, team, opponent);
}

function renderMatchOutlook(score, team, opponent) {
  const {outlook} = score;
  $("#matchOutlook").hidden = !outlook;
  if (!outlook) return;

  const showSplit = (selector, ours) => {
    const oursText = ours.toFixed(1) + "%";
    const theirsText = (100 - ours).toFixed(1) + "%";
    const row = $(selector);
    popText(selector, oursText + " / " + theirsText);
    row.setAttribute("aria-label", team + " " + oursText + ", " + opponent + " " + theirsText);
  };
  showSplit("#strengthOutlook", outlook.strength);
  $("#draftOutlookRow").hidden = !score.fullProjection;
  if (score.fullProjection) showSplit("#draftOutlook", outlook.adjusted);
  const rosterNote = outlook.rostersKnown ? "Latest recorded GRID lineups" : "Roster strength unavailable for this matchup";
  const evidence = outlook.draftValidated ? "" : " · Draft benefit uncertain in backtest";
  popText("#matchOutlookNote", rosterNote + " · Through " + outlook.dataThrough + evidence);
}
