import {rankingMode} from "./settings.mjs";
import {$, canApply, champName, escapeHtml, portrait, roleIcon, signedPoints, titleCase, ui} from "./shared.mjs";
import {readMarkup} from "./opinion.mjs";

const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

function showLoading(host, message, error) {
  const state = error ? "error" : "loading";
  if (host.dataset.analysisState === state) return;
  const folder = error || reducedMotion.matches ? null : host.querySelector(":scope > .rec-folder");
  const title = folder && host.querySelector(":scope > .rec-title");
  const height = folder ? host.offsetHeight : 0;
  host.dataset.analysisState = state;
  // Keep keyboard focus on the panel when the focused card is about to be replaced (for example after Enter
  // recorded its pick), instead of letting it fall back to the page body.
  if (host.contains(document.activeElement)) {
    host.tabIndex = -1;
    host.focus({preventScroll: true});
  }
  host.innerHTML = error ? '<p class="sample">Analysis unavailable.</p>'
    : '<div class="recommendation-loading" role="status" aria-label="' + escapeHtml(message) + '">'
      + '<i class="rec-skeleton-title" aria-hidden="true"></i>'
      + '<div class="rec-skeleton-tabs" aria-hidden="true"><i></i><i></i><i></i></div>'
      + '<div class="rec-skeleton-panel" aria-hidden="true"><i></i><i></i><i></i><i></i></div></div>';
  if (!folder) return;

  const layer = document.createElement("div");
  layer.className = "recommendation-exit";
  layer.inert = true;
  layer.setAttribute("aria-hidden", "true");
  layer.style.height = height + "px";
  for (const element of folder.querySelectorAll("[id]")) element.removeAttribute("id");
  layer.append(title, folder);
  host.append(layer);
  layer.animate([{opacity: 1, transform: "none", filter: "blur(0)"}, {opacity: 0, transform: "translateY(-6px)", filter: "blur(2px)"}],
    {duration: 240, easing: "cubic-bezier(.4,0,.2,1)", fill: "forwards"}).finished.then(() => layer.remove(), () => layer.remove());
}

const ROLES = ["Top", "Jungle", "Mid", "Bot", "Support"];
const EASE = "cubic-bezier(.22,1,.36,1)";
// Last markup per panel, so a render with nothing new keeps the panel (and its selected candidate) as is.
const rendered = new WeakMap();

// Fade the skeleton out over the arriving content instead of cutting it away.
function fadeOutLoading(host, loading) {
  const layer = document.createElement("div");
  layer.className = "recommendation-exit";
  layer.inert = true;
  layer.setAttribute("aria-hidden", "true");
  layer.style.height = host.offsetHeight + "px";
  loading.removeAttribute("role");
  layer.append(loading);
  host.append(layer);
  layer.animate([{opacity: 1}, {opacity: 0}], {duration: 260, easing: "ease-out", fill: "forwards"})
    .finished.then(() => layer.remove(), () => layer.remove());
}

function easeIn(element, delay, from = "translateY(6px)") {
  return element.animate([{opacity: 0, transform: from}, {opacity: 1, transform: "none"}],
    {duration: 320, delay, easing: EASE, fill: "backwards"});
}

export function renderRecommendationLoading(error) {
  showLoading($("#recommendations"), "Preparing recommendations…", error);
  showLoading($("#opponentRecommendations"), "Scouting the opponent…", error);
}

// Reasons that move the ranking come first, context-only notes after them, and the possible line last.
function reasonWeight(row) {
  return row.label === "Possible line" ? 2 : row.context ? 1 : 0;
}

function renderCardReasons(rows) {
  return [...rows].sort((a, b) => reasonWeight(a) - reasonWeight(b)).map(row => '<span class="rec-reason"><strong>' + escapeHtml(row.label) + '</strong> '
    + escapeHtml(row.text) + (row.context ? ' <span class="rec-context">(context)</span>' : '') + '</span>').join("");
}

const VERDICT_TONES = {top: "good", good: "good", tradeoff: "mixed", playable: "mixed", weak: "poor", risky: "poor",
  avoid: "bad", unknown: "mixed", flex: "mixed"};

function cardReason(label, text, context = false) {
  return '<span class="rec-reason"><strong>' + escapeHtml(label) + '</strong> ' + escapeHtml(text)
    + (context ? ' <span class="rec-context">(context)</span>' : '') + '</span>';
}

// A card shows three reasons. Lines that matter to a coach even when they rank lower take a place first: what
// the pick adds to the preferred composition, a lane swap it also allows, and who plays it. Why? has them all.
const KEPT_LINES = ["Readiness", "Preferred plan", "Swap option", "Player pool"];
// A read on the revealed lane opponent says more than general evidence, so it takes the first open line.
const LANE_READS = ["Lane edge", "Good matchup"];
const CARD_REASONS = 3;

function cardStrengths(strengths) {
  const kept = strengths.filter(item => KEPT_LINES.includes(item.label)).slice(0, CARD_REASONS - 1);
  const others = strengths.filter(item => !kept.includes(item));
  const lane = others.filter(item => LANE_READS.includes(item.label));
  const rest = [...lane, ...others.filter(item => !lane.includes(item))].slice(0, CARD_REASONS - kept.length);
  return strengths.filter(item => kept.includes(item) || rest.includes(item));
}

// The card shows the same read as the Why? Overview, cut to fit: verdict, best reasons, every trade-off.
function renderCardRead(row) {
  const read = row.read;
  if (!read) return renderCardReasons(row.cardReasons);
  const group = (tone, title, items) => items.length ? '<div class="rec-group" data-tone="' + tone + '"><span class="rec-group-title">'
    + title + '</span>' + items.map(item => cardReason(item.label, item.text)).join("") + '</div>' : "";
  // Below the read: the win rate, how common the move is, and the possible line. Other notes are in Why?.
  const listed = new Set([...read.strengths, ...read.risks].map(item => item.text));
  const extras = (row.cardReasons || []).filter(entry => entry.label === "Possible line" && !listed.has(entry.text));
  const win = (row.cardReasons || []).find(entry => entry.label === "Win rate");
  const rank = read.rank && read.verdict.level !== "flex" ? '<span class="rec-rank">Engine rank #' + read.rank + '</span>' : "";
  return '<div class="rec-verdict-line"><span class="rec-verdict" data-tone="' + (VERDICT_TONES[read.verdict.level] || "mixed")
    + '" title="' + escapeHtml(read.verdict.text) + '">' + escapeHtml(read.verdict.label) + '</span>' + rank + '</div>'
    + (read.note ? '<p class="rec-note"><strong>Coach note</strong> ' + escapeHtml(read.note) + "</p>" : "")
    + group("good", read.kind === "pick" ? "Why it works" : "Why ban it", cardStrengths(read.strengths))
    + group("risk", "Trade-offs", read.risks.slice(0, 3))
    + (read.risks.length ? "" : '<span class="rec-reason rec-clear">No clear trade-off in the evidence.</span>')
    + (win && !listed.has(win.text) ? cardReason(win.label, win.text, win.context) : "")
    + (read.popularity ? cardReason("How common", read.popularity) : "")
    + extras.map(entry => cardReason(entry.label, entry.text, entry.context)).join("");
}

// With every pick in, the panel lists the lineup: lane, champion and the player who has it.
function finalLineup(opponent) {
  const {state, finished, analysis, playerPools} = ui.result;
  const game = finished ? state.games.at(-1) : null;
  const ours = game ? game.side : state.config.side;
  const side = opponent ? (ours === "blue" ? "red" : "blue") : ours;
  const lanes = analysis?.lanes?.[side] || {};
  const players = playerPools?.[opponent ? "opponent" : "team"] || [];
  const picks = (game ? game.actions : state.actions)
    .filter(move => move.kind === "pick" && move.side === side && move.id)
    .map(move => ({id: move.id, role: lanes[move.id]?.role || ""}))
    .sort((a, b) => (ROLES.indexOf(a.role) + 6) % 6 - (ROLES.indexOf(b.role) + 6) % 6);
  return '<ul class="final-lineup" data-side="' + side + '">' + picks.map(({id, role}) => {
    const player = players.find(entry => entry.role === role)?.name;
    return '<li><span class="rec-portrait">' + portrait(id) + '</span><span><strong>' + escapeHtml(champName(id)) + '</strong><small>'
      + escapeHtml([role, player].filter(Boolean).join(" · ") || "Lane unresolved") + '</small></span>'
      + (role ? roleIcon(role, role) : "") + '</li>';
  }).join("") + '</ul>';
}

function renderOptions(target, action, rows, opponent = false) {
  const host = $(target);
  const loading = host.querySelector(":scope > .recommendation-loading");
  const outgoing = host.querySelector(":scope > .recommendation-exit");
  const wasReady = host.dataset.analysisState === "ready";
  host.dataset.analysisState = "ready";
  if (ui.result.choiceTurn) {
    rendered.delete(host);
    host.innerHTML = '<p class="sample">Waiting for Right of Choice.</p>';
    return;
  }
  const label = action ? "Next " + action.kind : (opponent ? "Opponent draft complete" : "Our draft complete");
  const cards = rows.map((row, index) => {
    const swing = row.draftDelta == null ? null : row.draftDelta * (opponent ? -1 : 1);
    const swingClass = swing > 0 ? " gain" : swing < 0 ? " loss" : "";
    const impact = swing == null ? "Preview unavailable" : "<strong>Us " + signedPoints(swing)
      + "</strong><span>Opp " + signedPoints(-swing) + "</span>";
    const name = champName(row.id);
    const applyLabel = "Record " + (opponent ? "opponent " : "our ") + row.kind + " " + name;
    const lane = row.optionalFlex ? "Optional flex" : row.primaryLane ? roleIcon(row.primaryLane, row.primaryLane) : "";
    return '<article role="tabpanel" id="' + host.id + '-panel-' + index + '" aria-labelledby="' + host.id + '-tab-' + index
      + '" class="rec recommendation-detail' + (row.optionalFlex ? " flex-rec" : index === 0 ? " primary-rec" : "") + '" hidden>'
      + '<div class="rec-detail-heading"><div class="rec-name">' + escapeHtml(name)
      + (lane ? '<small class="rec-lane">' + lane + '</small>' : '') + '</div>'
      + '<div class="rec-impact' + swingClass + '">' + impact + '</div>'
      + '<button type="button" class="rec-why" data-recommendation="' + index
      + '" aria-label="Why ' + escapeHtml((opponent ? "opponent " : "") + row.kind + ' ' + name) + '?" title="Why?">?</button></div>'
      + '<div class="rec-summary" tabindex="0">' + renderCardRead(row) + '</div>'
      + '<div class="rec-detail-actions"><button type="button" class="button subtle" data-apply-recommendation="' + index
      + '" aria-label="' + escapeHtml(applyLabel) + '"' + (canApply(action, row.id) ? "" : " disabled") + '>'
      + (row.kind === "pick" ? "Pick " : "Ban ") + escapeHtml(name) + '</button></div></article>';
  });
  const fallback = action ? '<p class="sample">No ranked options for this slot.</p>' : finalLineup(opponent);
  const stage = rows[0]?.pickStage;
  const title = label + (stage ? " · " + stage : "");
  const tabs = rows.map((row, index) => {
    const label = escapeHtml(champName(row.id));
    const actionAttrs = canApply(action, row.id) && row.kind === action.kind
      ? ' data-apply-recommendation="' + index + '" aria-description="Press Enter to ' + row.kind + '."'
        + ' title="Click to ' + row.kind + ' ' + label + '"'
      : '';
    return '<button type="button" role="tab"'
      + (row.optionalFlex ? ' class="flex-tab"' : index === 0 ? ' class="primary-tab"' : '') + ' id="' + host.id + '-tab-' + index
      + '" data-rec-tab="' + index + '" aria-controls="' + host.id + '-panel-' + index
      + '"' + actionAttrs + '><span class="rec-portrait">' + portrait(row.id) + '</span><span>' + label + '</span></button>';
  }).join("");
  const markup = '<div class="rec-title">' + title + '</div>'
    + (tabs ? '<div class="rec-folder"><div class="rec-tabs" role="tablist" aria-label="' + (opponent ? "Opponent candidates" : "Draft candidates") + '">'
      + tabs + '</div>' + cards.join("") + '</div>' : fallback);
  if (wasReady && !loading && rendered.get(host) === markup) return;
  rendered.set(host, markup);
  host.innerHTML = markup;
  const folder = host.querySelector(":scope > .rec-folder");
  if (folder) selectRecommendation(host, 0);
  if (outgoing) host.append(outgoing);
  if (!loading || reducedMotion.matches) return;
  fadeOutLoading(host, loading);
  const delay = outgoing ? 70 : 30;
  easeIn(host.querySelector(":scope > .rec-title"), delay, "translateY(4px)");
  if (!folder) return;
  easeIn(folder, delay, "translateY(8px)");
  for (const [index, tab] of [...folder.querySelectorAll("[data-rec-tab]")].entries()) {
    tab.animate([{opacity: 0, transform: "translateY(6px) scale(.96)"}, {opacity: 1, transform: "none"}],
      {duration: 340, delay: delay + 60 + 55 * index, easing: EASE, fill: "backwards"});
  }
  revealPanel(folder.querySelector(".recommendation-detail:not([hidden])"), delay + 120);
}

// Ease a candidate's details in, reasons one after another. The card frame itself never moves,
// so its border stays joined to the selected tab, even for the first and last tabs.
function revealPanel(panel, delay = 0, from = "translateY(6px)") {
  if (!panel || reducedMotion.matches) return;
  const heading = panel.querySelector(":scope > .rec-detail-heading");
  const reasons = [...panel.querySelectorAll(".rec-reason")];
  const actions = panel.querySelector(":scope > .rec-detail-actions");
  if (heading) easeIn(heading, delay, from);
  for (const [index, reason] of reasons.entries()) easeIn(reason, delay + 50 + 45 * index, from);
  if (actions) easeIn(actions, delay + 80 + 45 * reasons.length, from);
}

function selectRecommendation(host, index, focus = false) {
  const tabs = [...host.querySelectorAll(":scope > .rec-folder .rec-tabs > button")];
  const previous = tabs.findIndex(tab => tab.getAttribute("aria-selected") === "true");
  for (const [i, tab] of tabs.entries()) {
    const selected = i === index;
    tab.setAttribute("aria-selected", String(selected));
    tab.tabIndex = selected ? 0 : -1;
    const panel = document.getElementById(tab.getAttribute("aria-controls"));
    panel.hidden = !selected;
  }
  // Switching candidates slides the new details in from the side it sits on.
  if (previous >= 0 && previous !== index) {
    const panel = document.getElementById(tabs[index].getAttribute("aria-controls"));
    panel.getAnimations({subtree: true}).forEach(animation => animation.cancel());
    revealPanel(panel, 0, index > previous ? "translateX(10px)" : "translateX(-10px)");
  }
  if (focus) tabs[index].focus();
}

export function bindRecommendationTabs() {
  for (const host of [$("#recommendations"), $("#opponentRecommendations")]) {
    host.addEventListener("pointermove", event => {
      const tab = event.target.closest("[data-rec-tab]");
      if (event.pointerType === "mouse" && tab && tab.getAttribute("aria-selected") !== "true") {
        selectRecommendation(host, Number(tab.dataset.recTab));
      }
    });
    host.addEventListener("click", event => {
      const tab = event.target.closest("[data-rec-tab]");
      if (tab) selectRecommendation(host, Number(tab.dataset.recTab));
    });
    host.addEventListener("keydown", event => {
      const tab = event.target.closest("[data-rec-tab]");
      if (!tab) return;
      const current = Number(tab.dataset.recTab);
      const last = tab.parentElement.children.length - 1;
      const next = {ArrowRight: current === last ? 0 : current + 1,
        ArrowLeft: current ? current - 1 : last, Home: 0, End: last}[event.key];
      if (next == null) return;
      event.preventDefault();
      selectRecommendation(host, next, true);
    });
  }
}

export function renderRecommendations() {
  const {analysis, next} = ui.result;
  const {nextUs, recommendations, nextOpponent, opponentRecommendations, sample} = analysis;
  renderOptions("#recommendations", nextUs, recommendations);
  renderOptions("#opponentRecommendations", nextOpponent, opponentRecommendations, true);
  const scout = sample.opponentGames + " opponent games in GRID";
  const ready = nextUs && next && next.side !== nextUs.side ? "Assumes the opponent’s projected moves first." : "";
  const mode = rankingMode(ui.result.state.config);
  const label = $("#settingsForm").elements.rankingMode.querySelector('option[value="' + mode + '"]')?.textContent;
  const history = !analysis.responseModel ? "GRID response data unavailable. Using original ranking."
    : mode === "phase" ? "Phase weights · Advisory evidence in Why?"
    : "Experimental scoring · " + label;
  $("#recommendationContext").textContent = nextUs ? [ready, scout, history].filter(Boolean).join(" · ") : "";
  const forecast = nextOpponent && next && next.side !== nextOpponent.side ? "Assumes our projected moves first." : "";
  $("#opponentContext").textContent = nextOpponent ? [forecast, "Ranked by strategic value."].filter(Boolean).join(" ") : "";

}

function decisionEvidence(row, add) {
  const {ban, pressure, history, composition, flex} = row.advisory || {};
  const name = champName(row.id);
  const notes = [];
  if (ban) {
    const pair = (them, us) => {
      const picks = ["They take " + champName(them), "We take " + champName(us)];
      return (ban.first ? picks.reverse() : picks).join(" → ");
    };
    notes.push(["Ban or leave open", [
      "Leave open · " + pair(row.id, ban.allowReply) + ".",
      "Ban " + name + " · " + pair(ban.replacement, ban.banReply) + ".",
      ban.sameRole && ban.sameRole !== ban.replacement && "Another " + ban.role + " option · " + champName(ban.sameRole) + ".",
      ban.ownPriority && "We also give up a potential priority pick.",
      ban.gap > 0 ? "The replacement looks weaker in this exchange." :
        ban.gap < 0 ? "The replacement looks stronger in this exchange." : "Both exchanges look even.",
      "Simulated next picks only. Later bans are excluded."
    ]]);
  }
  if (pressure) {
    const player = ui.result.playerPools.opponent?.[pressure.index]?.name || "Opponent";
    const options = pressure.alternatives.map(([cid,n]) => champName(cid) + " (" + n + ")");
    notes.push(["Player pool pressure", [
      player + " · Inferred " + pressure.role + " · Recorded games on " + name + " · " + pressure.games + ".",
      "Observed options in role · " + (pressure.remaining + 1) + " → " + pressure.remaining + ".",
      options.length ? "Most played remaining · " + options.join(", ") + "." : "No other eligible pick observed for this player."
    ]]);
  }
  if (composition) {
    const c = composition;
    const tools = Object.entries(c.tools).map(([label,n]) => label + " " + n + " → " + (n+1));
    notes.push(["Composition after this pick", [
      tools.length && "Champions with each tool · " + tools.join(", ") + ".",
      c.plan && (c.previous ? c.previous + " → " : "") + c.plan + ". Execution difficulty · "
        + (c.difficulty ? c.difficulty + " → " : "") + c.execution + ".",
      c.call, c.resolved?.length && "Risk removed · " + c.resolved[0].split(".")[0] + ".",
      c.risks?.length && "Watch · " + c.risks[0]
    ]]);
  }
  if (flex) {
    notes.push(["Role flexibility", [
      name + " · " + flex.roles.join("/") + ".",
      "Feasible assignments · " + flex.before + " → " + flex.after + ".",
      flex.surviving < flex.before && flex.surviving + " of " + flex.before + " original assignments remain feasible.",
      ...Object.entries(flex.narrowed).map(([id,roles]) => champName(id) + " narrows to " + roles.join("/") + ".")
    ]]);
  }
  if (history) {
    const h = history;
    notes.push(["Historical draft patterns", [
      h.team && "Our team " + (row.kind === "ban" ? "banned " : "picked ") + name + " at this slot in " + h.team.join("/") + " drafts.",
      h.sequence && "After " + h.last.map(id => champName(id)).join(" → ") + " at this slot · " + h.sequence.join("/") + " drafts across teams.",
      h.overlap && "Same slot with at least two matching picks on the same sides · " + h.overlap.join("/") + " drafts across teams.",
      h.earlierBans && "Our earlier bans on " + name + " this series · " + h.earlierBans + ".",
      (h.team || h.sequence || h.overlap) && "Slot counts include drafts where the champion was unavailable."
    ]]);
  }
  if (notes.length && row.projectedBefore?.length) {
    add({}, "Assumes these moves first", row.projectedBefore.map(m => m.side + " " + m.kind + " " + champName(m.id)).join(" → "));
  }
  for (const [label, parts] of notes) add({}, label, parts.filter(Boolean).join("\n"));
}

function strategyEvidence(row, line) {
  const {trade, lane, proficiency, resources} = row.strategySignals || {};
  let scored = "", advisory = "";
  const add = (signal, label, detail) => {
    if (signal.points != null) scored += line(label, signal.points, detail);
    else advisory += '<li><div><strong>' + escapeHtml(label) + '</strong><p>' + escapeHtml(detail).replaceAll("\n", "<br>") + '</p></div></li>';
  };
  decisionEvidence(row, add);
  const pkg = row.package || row.explorationPackage;
  if (pkg) {
    const sequence = champName(row.id) + (pkg.adjacent ? " then " : " → opposing picks → ") + champName(pkg.partner);
    const risk = !pkg.adjacent && pkg.otherLines ? " The opponent took " + champName(row.id)
      + " in " + pkg.steals + "/" + pkg.otherLines + " other simulated lines." : "";
    add(pkg, "Recommended package", sequence + ". Seen " + pkg.pairCount + " times in this order and "
      + pkg.reverseCount + " times reversed at these slots." + risk);
  }
  if (trade) {
    const replies = trade.worst.filter(m => m.side !== ui.result.state.config.side)
      .map(m => m.kind + " " + champName(m.id)).join(" → ");
    add(trade, "Response risk", "Worst reply searched · " + replies + ". Expected utility "
      + signedPoints(trade.expected, 2) + " across " + trade.paths + " paths. Worst utility "
      + signedPoints(trade.floor, 2) + ". See Branches for the full line.");
  }
  if (lane) add(lane, lane.role + " · " + ({revealed:"Revealed matchup", preserve:"Save counterpick", blind:"Blind safety"})[lane.mode],
    (lane.mode === "revealed" ? "Against " : "Possible answer · ") + champName(lane.opposing)
    + " · " + signedPoints(lane.gold, 0) + " adjusted lane gold across " + lane.games + " games.");
  if (proficiency) {
    const player = ui.result.playerPools[row.kind === "ban" ? "opponent" : "team"]?.[proficiency.index];
    add(proficiency, "Player proficiency", [player?.name, "Inferred " + proficiency.role].filter(Boolean).join(" · ")
      + " · " + proficiency.games + " appearances, " + proficiency.recent + " in the last 12. Adjusted record "
      + signedPoints(100*proficiency.form, 1) + " pp versus player baseline."
      + (proficiency.flex.length > 1 ? " Flex · " + proficiency.flex.join("/") : ""));
  }
  if (resources) {
    const cost = r => r.role ? r.role + " (" + r.depth + " observed options), loss " + r.loss : "no measured loss";
    add(resources, "Fearless resources", resources.expected + " expected games left assuming even odds. "
      + "Our pool · " + cost(resources.ours) + ". Their pool · " + cost(resources.theirs) + ".");
  }
  if (row.executionRead) {
    const read = row.executionRead;
    add({}, "Composition after projected moves", "Projected line · " + read.locks + "/10 picks · "
      + read.plan + ". " + read.strength + " " + read.risk);
  }
  return {scored, advisory};
}

function responsePanel(row) {
  const response = row.pickResponse;
  const fallback = response?.reason || (response
    ? "No legal reply could be forecast from this lineup." : "No GRID forecast is available for this pick.");
  if (!response?.rows?.length) return '<p class="sample">' + escapeHtml(fallback) + '</p>';
  const count = ([n, total]) => total ? n + "/" + total : "No sample";
  const moveList = moves => moves.map(move =>
    move.side + " " + move.kind + " " + champName(move.id)).join(" → ");
  return '<section><h3>Predicted opponent pick · #' + response.slot + '</h3>'
    + (response.before.length ? '<p class="sample">Before this pick · ' + escapeHtml(moveList(response.before)) + '</p>' : '')
    + (response.followup.length ? '<p class="sample">Assumed follow-up · ' + escapeHtml(moveList(response.followup)) + '</p>' : '')
    + '<p class="sample">GRID draft history after picking ' + escapeHtml(champName(row.id))
    + '. Counts describe past drafts.</p><ul>'
    + response.rows.map(option => '<li class="why-reply"><div class="rec-portrait">' + portrait(option.id)
      + '</div><div><strong>' + escapeHtml(champName(option.id)) + '</strong>'
      + '<p>Opponent picks ' + count(option.team) + ' · GRID slot ' + count(option.slot) + '</p>'
      + '<p>After ' + escapeHtml(champName(response.previous)) + ' at this slot · ' + count(option.after)
      + (option.after[1] > 0 && option.after[1] < 8 ? ' · Small sample' : '') + '</p></div></li>').join('')
    + '</ul></section>';
}

function renderEvidenceTabs(groups) {
  const tabs = $("#recommendationTabs");
  const evidence = $("#recommendationEvidence");
  tabs.innerHTML = groups.map(([label], i) => '<button type="button" role="tab" id="why-tab-' + i
    + '" aria-controls="why-panel-' + i + '">' + label + '</button>').join('');
  evidence.innerHTML = groups.map(([, body], i) => '<div class="why-panel" role="tabpanel" id="why-panel-' + i
    + '" aria-labelledby="why-tab-' + i + '" tabindex="0">' + body + '</div>').join('');
  const activate = (index, focus = false) => {
    [...tabs.children].forEach((tab, i) => {
      tab.setAttribute("aria-selected", String(i === index));
      tab.tabIndex = i === index ? 0 : -1;
      evidence.children[i].hidden = i !== index;
    });
    evidence.scrollTop = 0;
    if (focus) tabs.children[index].focus();
  };
  [...tabs.children].forEach((tab, index) => tab.addEventListener("click", () => activate(index)));
  tabs.onkeydown = event => {
    const index = [...tabs.children].indexOf(event.target);
    if (index < 0) return;
    const last = groups.length - 1;
    const previous = index === 0 ? last : index - 1, following = index === last ? 0 : index + 1;
    const target = {ArrowLeft: previous, ArrowUp: previous, ArrowRight: following, ArrowDown: following,
      Home: 0, End: last}[event.key];
    if (target == null) return;
    event.preventDefault();
    activate(target, true);
  };
  activate(0);
}

export function showRecommendation(index, opponent = false) {
  const {recommendations, opponentRecommendations, sample} = ui.result.analysis;
  const options = opponent ? opponentRecommendations : recommendations;
  const row = options[index];
  if (!row) return;
  const title = row.kind[0].toUpperCase() + row.kind.slice(1) + " " + champName(row.id);
  $("#recommendationPortrait").innerHTML = portrait(row.id);
  $("#recommendationTitle").textContent = title;
  const summaryLine = row.tagline || "Draft recommendation";
  $("#recommendationSubtitle").textContent = summaryLine;
  $("#recommendationSubtitle").title = summaryLine;
  const details = (opponent ? ui.result.state.config.opponent + " view · " : "")
    + "Option " + (index + 1) + " of " + options.length
    + (sample.outcomeGames ? " · GRID archive · " + sample.outcomeGames + " games" : "")
    + (row.rankTuned ? " · Tuned " + row.kind + " rank" : "");
  const line = (label, points, detail = "", digits = 3) => '<li><div><strong>' + escapeHtml(label)
    + '</strong>' + (detail ? '<p>' + escapeHtml(detail) + '</p>' : '') + '</div><span>'
    + (points == null ? '—' : signedPoints(points, digits)) + '</span></li>';
  const explain = entry => {
    if (!entry.rawPoints || entry.weight == null || entry.weight === 1) return entry.detail;
    const weight = entry.weight === 0 ? "Shown for context, zero ranking weight."
      : "Raw " + signedPoints(entry.rawPoints, 3) + " × " + entry.weight + " ranking weight.";
    return entry.detail + " " + weight;
  };
  const list = (title, rows, empty, digits = 3) => '<section><h3>' + title + '</h3>'
    + (rows.length ? '<ul>' + rows.map(entry => line(entry.label, entry.points, explain(entry), digits)).join('') + '</ul>'
      : '<p class="sample">' + empty + '</p>') + '</section>';
  const weights = row.finalWeights || {draft: row.rankWeights.draft, fit: row.rankWeights.shortlist};
  const {scored, advisory} = strategyEvidence(row, line);
  const totals = row.optionalFlex
    ? line("Optional flex", null, "Draft score previews the champion pick. The lane plan is advisory.")
    : line("Draft score contribution", row.draftRankPoints, row.draftDelta == null
    ? "Projection unavailable." : signedPoints(row.draftDelta) + " draft points × " + weights.draft + " weight.")
    + line("Draft fit and recent priorities", row.fitRankPoints,
      "Shortlist " + row.score.toFixed(2) + " ÷ " + row.shortlistScale + " × " + weights.fit + " weight.")
    + line("GRID scouting", row.scoutRankPoints ?? row.scoutingPoints) + line("Fearless effect", row.fearlessPoints)
    + (row.kind === "pick" && !row.optionalFlex ? line("Later pick effect", row.laterRankPoints || 0,
      "Matchup evidence weighted by simulated continuations. Scenario weights are heuristic.") : "")
    + (row.pickStage ? line(row.pickStage === "Early pick" ? "Early pick priority" : "Late counterpick",
      row.stageRankPoints ?? row.stagePoints, "Slot-specific adjustment.") : "")
    + (row.duoReasons.length ? line("Duo strength and timing", row.duoRankPoints ?? row.duoPoints,
      "Pick rates use team drafts with both roles inferred. Win rates are for games played with the pair.") : "")
    + (row.strategyReasons?.length ? line("Draft strategy", row.strategyRankPoints ?? row.strategyPoints,
      "Heuristic adjustment based on the visible drafts and available scouting.") : "")
    + (row.phaseWeights && ui.result.state.config.phaseWeights ? line("Phase weights", null,
      "Forecast ×" + row.phaseWeights[0] + " · Demand ×" + row.phaseWeights[1] + " · Continuation ×" + row.phaseWeights[2]) : "")
    + scored
    + (row.contextRank ? line("Context forecast", row.contextPoints ?? 0,
      (row.contextAdded ? "Added to the shortlist" : "In the original shortlist") + " · Forecast #" + row.contextRank
      + (row.contextPoints == null ? " · Retrieval only" : " · Higher ranks receive more weight.")) : "")
    + (row.responseEvidence ? line(ui.result.state.config.contextual ? "Contextual demand" : "Historical demand", row.demandPoints,
      "Recorded at this slot in " + row.responseEvidence.slotCount + "/" + row.responseEvidence.slotGames
      + " recent drafts. " + (!row.responseEvidence.usePools ? "Individual pools disabled."
      : row.responseEvidence.poolGames == null ? "No recorded lineup available."
      : "Most games on this champion by one player in the latest " + (row.kind === "ban" ? "opposing" : "acting")
      + " lineup · " + row.responseEvidence.poolGames + " in up to 45 appearances.")) : "")
    + (row.rotationMoves?.length ? line("Multi-turn adjustment",
      row.rotationPoints - (row.signalPoints ?? 0) - (row.package?.points ?? 0) - (row.contextPoints ?? 0) - (row.demandPoints ?? 0),
      row.responseEvidence ? "Replies weighted by draft order and the selected historical evidence."
      : "Simulated reply and follow-up. The search favors strong opposing answers. This is one possible line.") : "")
    + (row.preferenceNeeds?.length ? line("Preferred composition", row.preferencePoints, row.kind === "ban"
      ? "Removes " + row.preferenceNeeds.join(" and ") + ", which breaks " + ui.result.state.config.preferredComposition
        + ". Set in Composition preferences: +0.6 for a ban that protects the plan, +0.15 more when it covers two threats."
      : "Adds " + row.preferenceNeeds.join(" and ") + " for " + ui.result.state.config.preferredComposition
        + ". Set in Composition preferences: +1.0 for a core piece of the plan, +0.5 for a supporting piece,"
        + " +0.25 for each further piece.") : "")
    + (row.readinessPoints ? line("Readiness", row.readinessPoints, "Set by the coaching staff in Match prep.") : "")
    + line("Recommendation points", row.rankScore);
  const draftDrivers = row.swingDrivers.map(item => ({...item, detail: "Change in this factor after projecting the rest of the draft."}));
  const moves = list => list.map(m => titleCase(m.side) + " " + m.kind + " " + champName(m.id)).join(" → ");
  const context = [details, row.projectedBefore?.length && "Assumes first · " + moves(row.projectedBefore)]
    .filter(Boolean).map(text => '<p class="sample">' + escapeHtml(text) + '</p>').join("");
  const possible = row.rotationText ? '<section class="opinion-section"><h3>Possible line</h3><p class="sample">'
    + escapeHtml(row.rotationText) + '</p></section>' : "";
  const summary = row.read
    ? '<div class="opinion-body why-read">' + context + readMarkup(row.read, {alternatives: false}) + possible + '</div>'
    : '<div class="rec-dialog-summary">' + context + renderCardReasons(row.cardReasons) + '</div>';
  const groups = [["Overview", summary]];
  if (!opponent && row.kind === "pick") groups.push(["Opponent response", responsePanel(row)]);
  const strategy = (advisory ? '<section class="advisory-evidence"><h3>Strategic considerations</h3>'
      + '<p class="sample">Advisory only · No effect on ranking</p><ul>' + advisory + '</ul></section>' : "")
    + (row.duoReasons.length && !row.optionalFlex ? list("Lane duo evidence", row.duoReasons, "") : "")
    + (row.strategyReasons?.length ? list("Draft strategy evidence", row.strategyReasons, "") : "")
    + (row.pickStage && !row.optionalFlex ? list("Pick phase evidence", row.stageReasons, "No supported slot-specific evidence for this champion.") : "")
    + (row.kind === "pick" && !row.optionalFlex ? list("Later pick effect",
      row.laterPickReasons || [],
      "No likely opponent pick after this slot that this champion clearly counters.") : "")
    + list("Fearless effect", row.fearlessReasons, "No later Fearless adjustment for this position.");
  groups.push(["Strategy", strategy], ["Scouting",
    list("GRID scouting evidence", row.scoutingReasons, "No GRID outcome evidence for this option.")],
    ["Ranking", '<section><h3>' + (row.optionalFlex ? "How to use this flex" : "How this option ranked")
      + '</h3><ul>' + totals + '</ul></section>'
      + list("Draft score factors", draftDrivers, "No measurable factor change at the displayed precision.", 1)
      + list("Shortlist signals", row.shortlistReasons, "This option entered the shortlist on GRID scouting evidence.")
      + '<p class="sample">Small historical samples carry little or zero weight. Ranking adjustments are separate from the win outlook.</p>']);
  renderEvidenceTabs(groups);
  $("#recommendationDialog").showModal();
}
