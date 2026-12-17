import {rankingMode} from "./settings.mjs";
import {$, canApply, champName, escapeHtml, portrait, roleIcon, signedPoints, ui} from "./shared.mjs";

const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");

function center(rect) {
  return {x: rect.left + rect.width / 2, y: rect.top + rect.height / 2};
}

function collapsed(rect, target) {
  const point = center(rect);
  return {opacity: 0, transform: `translate(${target.x - point.x}px, ${target.y - point.y}px) scale(.09)`};
}

function showLoading(host, message, error) {
  const state = error ? "error" : "loading";
  if (host.dataset.analysisState === state) return;
  const origin = host.getBoundingClientRect();
  const outgoing = reducedMotion.matches ? [] : [...host.querySelectorAll(":scope > .rec")].map(card =>
    ({card: card.cloneNode(true), rect: card.getBoundingClientRect()}));
  host.dataset.analysisState = state;
  host.innerHTML = error ? '<p class="sample">Analysis unavailable.</p>'
    : '<div class="recommendation-loading" role="status"><span class="analysis-spinner" aria-hidden="true"></span>'
      + '<p class="sample">' + escapeHtml(message) + '</p></div>';
  if (!outgoing.length) return;

  const target = center((host.querySelector(".analysis-spinner") || host).getBoundingClientRect());
  const layer = document.createElement("div");
  layer.className = "recommendation-exit";
  layer.inert = true;
  layer.setAttribute("aria-hidden", "true");
  const effects = outgoing.map(({card, rect}, index) => {
    Object.assign(card.style, {left: (rect.left - origin.left) + "px", top: (rect.top - origin.top) + "px",
      width: rect.width + "px"});
    layer.append(card);
    return card.animate([{opacity: 1, transform: "none"}, collapsed(rect, target)],
      {duration: 190, delay: Math.min(index, 3) * 22, easing: "ease-in", fill: "forwards"}).finished;
  });
  host.append(layer);
  Promise.allSettled(effects).then(() => layer.remove());
}

export function renderRecommendationLoading(error) {
  showLoading($("#recommendations"), "Preparing recommendations…", error);
  showLoading($("#opponentRecommendations"), "Scouting the opponent…", error);
}

function renderCardReasons(rows) {
  return rows.map(row => '<span class="rec-reason"><strong>' + escapeHtml(row.label) + '</strong> '
    + escapeHtml(row.text) + (row.context ? ' <span class="rec-context">(context)</span>' : '') + '</span>').join("");
}

function renderOptions(target, action, rows, opponent = false) {
  const host = $(target);
  const spinner = host.querySelector(".analysis-spinner");
  const from = spinner && !reducedMotion.matches ? center(spinner.getBoundingClientRect()) : null;
  const outgoing = host.querySelector(".recommendation-exit");
  host.dataset.analysisState = "ready";
  if (ui.result.choiceTurn) {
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
    return '<div class="rec' + (row.optionalFlex ? " flex-rec" : index === 0 ? " primary-rec" : "") + '">'
      + '<button type="button" class="rec-select" data-apply-recommendation="' + index
      + '" aria-label="' + escapeHtml(applyLabel) + '"' + (canApply(action, row.id) ? "" : " disabled") + '>'
      + '<span class="rec-portrait">' + portrait(row.id) + '</span><span class="rec-name">' + escapeHtml(name)
      + (lane ? '<small class="rec-lane">' + lane + '</small>' : '') + '</span>'
      + '<span class="rec-impact' + swingClass + '">' + impact + '</span>'
      + '<span class="rec-summary">' + renderCardReasons(row.cardReasons) + '</span></button>'
      + '<button type="button" class="rec-why" data-recommendation="' + index
      + '" aria-label="Why ' + escapeHtml((opponent ? "opponent " : "") + row.kind + ' ' + name) + '?">Why?</button></div>';
  });
  const fallback = action ? '<p class="sample">No ranked options for this slot.</p>' : "";
  const hint = canApply(action) ? "Click to record" : "Draft Edge swing";
  const stage = rows[0]?.pickStage;
  const title = label + (stage ? " · " + stage : "");
  host.innerHTML = '<div class="rec-title">' + title
    + (cards.length ? '<span class="rec-basis">' + hint + '</span>' : '') + '</div>'
    + (cards.join("") || fallback);
  if (outgoing) host.append(outgoing);
  if (from) {
    [...host.querySelectorAll(":scope > .rec")].forEach((card, index) => {
      card.animate([collapsed(card.getBoundingClientRect(), from), {opacity: 1, transform: "none"}],
        {duration: 270, delay: (outgoing ? 100 : 0) + Math.min(index, 4) * 38,
          easing: "cubic-bezier(.2,.75,.35,1)", fill: "backwards"});
    });
  }
}

export function renderRecommendations() {
  const {analysis, next} = ui.result;
  const {nextUs, recommendations, nextOpponent, opponentRecommendations, sample} = analysis;
  renderOptions("#recommendations", nextUs, recommendations);
  renderOptions("#opponentRecommendations", nextOpponent, opponentRecommendations, true);
  const source = sample.source === "grid" ? "GRID" : "Synthetic demo";
  const scout = sample.opponentGames + " opponent games in " + source;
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
    const target = {ArrowUp: index === 0 ? last : index - 1,
      ArrowDown: index === last ? 0 : index + 1, Home: 0, End: last}[event.key];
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
    ? line("Optional flex", null, "Draft Edge previews the champion pick. The lane plan is advisory.")
    : line("Draft Edge contribution", row.draftRankPoints, row.draftDelta == null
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
    + line("Recommendation points", row.rankScore);
  const draftDrivers = row.swingDrivers.map(item => ({...item, detail: "Change in this factor after projecting the rest of the draft."}));
  const summary = '<div class="rec-dialog-summary"><p class="sample">' + escapeHtml(details) + '</p>'
    + renderCardReasons(row.cardReasons) + '</div>';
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
      + list("Draft Edge factors", draftDrivers, "No measurable factor change at the displayed precision.", 1)
      + list("Shortlist signals", row.shortlistReasons, "This option entered the shortlist on GRID scouting evidence.")
      + '<p class="sample">Small historical samples carry little or zero weight. Ranking adjustments are separate from the win outlook.</p>']);
  renderEvidenceTabs(groups);
  $("#recommendationDialog").showModal();
}
