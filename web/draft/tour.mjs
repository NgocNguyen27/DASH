import {$, showNotice, ui} from "./shared.mjs";
import {closeTeamFlyouts} from "./coaching.mjs";
import {showWorkspaceView} from "./macro.mjs";

// Each step points at one part of the draft workspace. `view` opens the matching tab when the workspace is
// narrow enough to show one panel at a time. Steps whose target is not on screen show as a centred card.
const STEPS = [
  {
    title: "Welcome to the draft workspace",
    body: ["This tour shows what each panel tells you and how to use it during a rehearsal. It takes about two minutes.",
      "Use the buttons or the arrow keys to move, and Esc to leave. Nothing in the tour changes your draft."],
  },
  {
    target: ".flow-top", title: "Whose turn it is",
    body: ["The pill shows the game number. The title names the team that acts now and whether it bans or picks, "
      + "coloured by map side.",
      "Undo removes the last action and Clear draft empties this game. Every change saves automatically."],
  },
  {
    target: "#steps", title: "Pick and ban order",
    body: ["The 20 slots follow the tournament draft: first bans (3 each), first picks, second bans (2 each), then final picks. "
      + "Blue and red mark each side's slots, and the highlighted slot is the current one.",
      "With Right of Choice, this area first asks the deciding team to choose map side or draft order."],
  },
  {
    target: ".sidebar-games", title: "Games in the series",
    body: ["Each game of the series is listed here. Finished games open read-only so you can review their drafts.",
      "With Fearless Draft, champions picked in earlier games are locked for both teams in later games."],
  },
  {
    target: "#ourTeam", title: "Your team",
    body: ["Your five picks and five bans. Each pick gets a lane tag with its projected role. A lock means every credible "
      + "role assignment agrees, and small role icons show other lanes it could flex to.",
      "The line at the bottom reads your composition as it forms. Click it for the strengths, main risk and checklist."],
  },
  {
    target: "#ourTeam .team-pool", title: "Player pools", optional: true,
    body: ["Opens each player's recent champions from GRID games, with how often they played them and their win records.",
      "Use it to spot comfort picks worth protecting, or the champions an opponent is likely to ban away from you."],
  },
  {
    target: "#opponentTeam", title: "Opponent team",
    body: ["The same view for the opponent: bans, picks with projected lanes, their composition with its strengths, and player pools.",
      "Watch flex picks here. A champion that can play two lanes keeps their final lineup hidden until late."],
  },
  {
    target: "#championPool", view: "board", title: "Champion pool",
    body: ["Click a champion to see the engine's read before you commit: a verdict, why it works, its trade-offs, "
      + "lane matchups against revealed picks and what the engine would take instead. Lock it in from there, "
      + "or Shift-click to record it at once. Search by name, filter by role or trait, and tick Available only "
      + "to hide banned, picked and Fearless-locked champions.",
      "Dimmed champions cannot be chosen. Skip ban records a missed ban."],
  },
  {
    target: ".our-analysis", view: "ours", title: "Draft assistant",
    body: ["Suggestions for your next action, best first. Us and Opp show how each option shifts the draft for you and "
      + "for the opponent.",
      "Reasons are ordered by importance: signals that moved the ranking come first, context notes follow, and the "
      + "Possible line, one way the draft could continue, comes last.",
      "The action button records the suggestion. The ? button opens the full evidence: scores, GRID records, matchups "
      + "and every signal behind the rank."],
  },
  {
    target: ".opponent-analysis", view: "opponent", title: "Opponent options",
    body: ["What the opponent is most likely to do at their next turn, ranked by strategic value and their GRID history.",
      "If you act before them, the forecast assumes your projected moves first. Use it to ban their priorities or deny a "
      + "pick they want."],
  },
  {
    target: "#draftScore", view: "edge", title: "Draft edge",
    body: ["The bar compares both drafts out of 100, using projected picks until the board is full. Replays did not show "
      + "that small gaps predict wins, so a gap under 5 points reads as too close to call.",
      "Win outlook adds team, roster and side strength when both teams are known."],
  },
  {
    target: "#gamePlan", view: "board", title: "Game plan",
    body: ["Once both teams lock five champions, the champion pool turns into the game plan.",
      "Open it for a map of lane matchups, jungle starts, roams, vision and objectives for both teams, with what to "
      + "focus on, protect and punish."],
    hiddenNote: "It appears here after all ten picks.",
  },
  {
    target: "#resultCta", title: "Record the result",
    body: ["After the draft, record the winner here. DASH then sets up the next game.",
      "With Right of Choice, the losing team picks map side or draft order and the winner gets the other. Fearless "
      + "locks carry over automatically."],
    hiddenNote: "This button appears once the draft is complete.",
  },
  {
    target: "#prepButton", title: "Match prep",
    body: ["Set who is playing, mark which champions each player has ready, and choose up to three picks to protect. "
      + "Notes you write here follow the pick into the briefing.",
      "Read the opponent report before the first ban: which bans to consider, which side to take, what they pick when it is "
      + "open, and what each player relies on. After each game, Match prep also shows what to change."],
  },
  {
    target: '#draftTools [data-tool="0"]', title: "Branches",
    body: ["Explore what-if lines without touching the board. Choose a candidate and see how the draft could continue, "
      + "with the plan for each branch."],
  },
  {
    target: '#draftTools [data-tool="1"]', title: "Compare",
    body: ["Put candidate bans or picks side by side to see how each changes the draft score and what it gives up."],
  },
  {
    target: "#settingsButton", title: "Match settings",
    body: ["Teams, series format, draft rules, map side and the ranking engine.",
      "Settings that can no longer change once the series has started are hidden, and the panel says why."],
  },
  {
    target: "#tourButton", title: "That's the tour",
    body: ["Open this guide again any time from here. Credits at the bottom of the workspace list the data sources."],
  },
];

const SEEN_KEY = "ledar.tour.offered";
const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
const tour = {layer: null, index: 0, returnFocus: null, view: "", frame: 0};

function visible(element) {
  if (!element || element.closest("[hidden]") || getComputedStyle(element).visibility === "hidden") return false;
  const rect = element.getBoundingClientRect();
  // Off-canvas panels (the phone games menu) keep their size but sit outside the viewport.
  return rect.width > 0 && rect.height > 0 && rect.right > 4 && rect.left < window.innerWidth - 4;
}

function stepTarget(step) {
  if (!step.target) return null;
  if (step.view && !visible(document.querySelector(step.target))) showWorkspaceView(step.view);
  const element = document.querySelector(step.target);
  return visible(element) ? element : null;
}

function steps() {
  // Optional steps drop out when their control is missing, such as player pools without GRID data.
  return STEPS.filter(step => !step.optional || document.querySelector(step.target));
}

function build() {
  const layer = document.createElement("div");
  layer.className = "tour-layer";
  layer.innerHTML = '<div class="tour-spot" aria-hidden="true"></div>'
    + '<section class="tour-card" role="dialog" aria-modal="true" aria-labelledby="tourTitle" aria-describedby="tourBody">'
    + '<header class="tour-head"><span class="tour-count" id="tourCount"></span>'
    + '<button type="button" class="tour-close" aria-label="Close tour">×</button></header>'
    + '<div class="tour-progress" aria-hidden="true"><span></span></div>'
    + '<h2 id="tourTitle"></h2><div id="tourBody" class="tour-body"></div>'
    + '<footer class="tour-foot"><button type="button" class="button ghost tour-skip">Skip tour</button>'
    + '<span class="tour-nav"><button type="button" class="button subtle tour-back">Back</button>'
    + '<button type="button" class="button accent tour-next">Next</button></span></footer></section>';
  layer.querySelector(".tour-close").addEventListener("click", closeTour);
  layer.querySelector(".tour-skip").addEventListener("click", closeTour);
  layer.querySelector(".tour-back").addEventListener("click", () => go(tour.index - 1));
  layer.querySelector(".tour-next").addEventListener("click", () => go(tour.index + 1));
  // Clicking the dimmed page must not strand keyboard focus behind the overlay.
  layer.addEventListener("pointerdown", event => {
    if (!event.target.closest(".tour-card")) event.preventDefault();
  });
  return layer;
}

function onKey(event) {
  if (!tour.layer) return;
  // Listened for on the document while the tour is open; handled keys stop here so the page behind
  // (popups, dialogs) does not react too.
  if (event.key === "Escape") {
    event.preventDefault();
    event.stopPropagation();
    closeTour();
  } else if (event.key === "ArrowRight" || event.key === "ArrowLeft") {
    event.preventDefault();
    event.stopPropagation();
    go(tour.index + (event.key === "ArrowRight" ? 1 : -1));
  } else if (event.key === "Tab") {
    const card = tour.layer.querySelector(".tour-card");
    if (!card.contains(document.activeElement)) {
      event.preventDefault();
      card.querySelector(".tour-next").focus();
      return;
    }
    const focusable = [...tour.layer.querySelectorAll(".tour-card button:not([hidden]):not(:disabled)")];
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  }
}

// While the tour is open, keep focus inside its card even if something else grabs it.
function onFocusIn(event) {
  const card = tour.layer?.querySelector(".tour-card");
  if (card && !card.contains(event.target)) card.querySelector(".tour-next").focus({preventScroll: true});
}

function place() {
  const layer = tour.layer;
  if (!layer) return;
  const step = steps()[tour.index];
  const target = step?.target ? document.querySelector(step.target) : null;
  const spot = layer.querySelector(".tour-spot");
  const card = layer.querySelector(".tour-card");
  const width = window.innerWidth;
  const height = window.innerHeight;
  const margin = 12;
  const gap = 16;
  const cardWidth = card.offsetWidth;
  const cardHeight = card.offsetHeight;
  let left = (width - cardWidth) / 2;
  let top = (height - cardHeight) / 2;
  if (visible(target)) {
    const pad = 6;
    const rect = target.getBoundingClientRect();
    const box = {left: Math.max(rect.left - pad, 4), top: Math.max(rect.top - pad, 4),
      right: Math.min(rect.right + pad, width - 4), bottom: Math.min(rect.bottom + pad, height - 4)};
    spot.hidden = false;
    spot.style.setProperty("left", box.left + "px");
    spot.style.setProperty("top", box.top + "px");
    spot.style.setProperty("width", Math.max(box.right - box.left, 0) + "px");
    spot.style.setProperty("height", Math.max(box.bottom - box.top, 0) + "px");
    const clampX = x => Math.min(Math.max(x, margin), width - cardWidth - margin);
    const clampY = y => Math.min(Math.max(y, margin), height - cardHeight - margin);
    // Beside, then below, then above the highlight; corners as fallbacks. The first spot that leaves the
    // highlight uncovered wins, otherwise the one that covers the least of it.
    const candidates = [
      [box.right + gap, clampY(box.top)], [box.left - gap - cardWidth, clampY(box.top)],
      [clampX(box.left), box.bottom + gap], [clampX(box.left), box.top - gap - cardHeight],
      [width - cardWidth - margin, margin], [margin, margin],
      [width - cardWidth - margin, height - cardHeight - margin], [margin, height - cardHeight - margin],
    ].map(([x, y]) => [clampX(x), clampY(y)]);
    const covered = ([x, y]) => Math.max(0, Math.min(x + cardWidth, box.right) - Math.max(x, box.left))
      * Math.max(0, Math.min(y + cardHeight, box.bottom) - Math.max(y, box.top));
    [left, top] = candidates.reduce((best, spot) => covered(spot) < covered(best) ? spot : best);
  } else {
    spot.hidden = true;
  }
  card.style.setProperty("left", Math.max(left, margin) + "px");
  card.style.setProperty("top", Math.max(top, margin) + "px");
}

function schedulePlace() {
  window.cancelAnimationFrame(tour.frame);
  tour.frame = window.requestAnimationFrame(place);
}

function go(index) {
  const list = steps();
  if (index >= list.length) {
    closeTour();
    return;
  }
  tour.index = Math.max(0, index);
  const step = list[tour.index];
  const layer = tour.layer;
  const target = stepTarget(step);
  layer.querySelector("#tourCount").textContent = `Step ${tour.index + 1} of ${list.length}`;
  layer.querySelector(".tour-progress span").style.setProperty("width", ((tour.index + 1) / list.length * 100) + "%");
  layer.querySelector("#tourTitle").textContent = step.title;
  const body = layer.querySelector("#tourBody");
  body.replaceChildren(...step.body.map(text => Object.assign(document.createElement("p"), {textContent: text})));
  if (step.target && !target && step.hiddenNote) {
    body.append(Object.assign(document.createElement("p"), {className: "tour-note", textContent: step.hiddenNote}));
  }
  layer.querySelector(".tour-back").disabled = tour.index === 0;
  const last = tour.index === list.length - 1;
  layer.querySelector(".tour-next").textContent = last ? "Finish" : tour.index === 0 ? "Start" : "Next";
  layer.querySelector(".tour-skip").hidden = last;
  const card = layer.querySelector(".tour-card");
  if (!reducedMotion.matches) {
    card.animate([{opacity: 0, transform: "translateY(6px) scale(.985)"}, {opacity: 1, transform: "none"}],
      {duration: 220, easing: "cubic-bezier(.2,.8,.2,1)"});
  }
  if (target) target.scrollIntoView({block: "nearest", inline: "nearest", behavior: reducedMotion.matches ? "auto" : "smooth"});
  place();
  // Smooth scrolling moves the target after this frame; place again once it settles.
  window.setTimeout(place, reducedMotion.matches ? 0 : 380);
  layer.querySelector(".tour-next").focus({preventScroll: true});
}

export function startTour() {
  if (tour.layer || $("#draftScreen").hidden) return;
  closeTeamFlyouts();
  // On phones the games menu covers the board; close it so every step is visible.
  if ($("#seriesMenuButton")?.getAttribute("aria-expanded") === "true") $("#seriesMenuBackdrop").click();
  tour.returnFocus = document.activeElement;
  tour.view = $(".workspace").dataset.view || "board";
  tour.layer = build();
  document.body.append(tour.layer);
  window.addEventListener("resize", schedulePlace);
  window.addEventListener("scroll", schedulePlace, true);
  document.addEventListener("keydown", onKey, true);
  document.addEventListener("focusin", onFocusIn);
  try {
    localStorage.setItem(SEEN_KEY, "1");
  } catch {
    // Private browsing can block storage; the tour still works.
  }
  go(0);
}

export function closeTour() {
  const layer = tour.layer;
  if (!layer) return;
  tour.layer = null;
  window.removeEventListener("resize", schedulePlace);
  window.removeEventListener("scroll", schedulePlace, true);
  document.removeEventListener("keydown", onKey, true);
  document.removeEventListener("focusin", onFocusIn);
  window.cancelAnimationFrame(tour.frame);
  showWorkspaceView(tour.view);
  const finish = () => layer.remove();
  if (reducedMotion.matches) finish();
  else {
    layer.classList.add("leaving");
    layer.addEventListener("animationend", finish, {once: true});
    // Background tabs skip animations; remove the layer regardless.
    window.setTimeout(finish, 260);
  }
  const back = tour.returnFocus;
  (back && back !== document.body && document.contains(back) && !back.closest("[hidden]") ? back : $("#tourButton"))?.focus({preventScroll: true});
}

// Offer the tour once per browser, the first time a draft workspace opens.
export function offerTour() {
  let seen = false;
  try {
    seen = localStorage.getItem(SEEN_KEY) === "1";
    localStorage.setItem(SEEN_KEY, "1");
  } catch {
    seen = true;
  }
  if (seen) return;
  const show = () => showNotice("New to the draft workspace? Take a two-minute tour.", "info", {label: "Start tour", run: startTour});
  // Match prep opens over the board on a new series, so wait until it closes.
  window.setTimeout(() => {
    const dialog = document.querySelector("dialog[open]");
    if (dialog) dialog.addEventListener("close", show, {once: true});
    else if (ui.result?.next) show();
  }, 600);
}

export function bindTour() {
  $("#tourButton").addEventListener("click", startTour);
}
