// A tilted Summoner's Rift for the game plan. Map coordinates are percentages of the
// minimap: blue base bottom-left, red base top-right.
import {champName, escapeHtml, failedImages, portrait, ui} from "./shared.mjs";

const CDN = "https://ddragon.leagueoflegends.com";
const ROLES = ["Top", "Jungle", "Mid", "Bot", "Support"];
const other = side => side === "blue" ? "red" : "blue";

const POSITIONS = {
  Top: {blue: [8, 31], red: [29, 8]},
  Jungle: {blue: [25, 53], red: [75, 47]},
  Mid: {blue: [42, 58], red: [58, 42]},
  Bot: {blue: [68, 92], red: [92, 60]},
  Support: {blue: [80, 88], red: [88, 80]},
};
const HUBS = {Top: [11, 11], Mid: [50, 50], Bot: [89, 89]};
const JUNGLES = {blue: {top: [22, 52], bot: [48, 80]}, red: {top: [52, 20], bot: [78, 48]}};
const PITS = {dragon: [67.5, 70.5], baron: [32.5, 29]};
// Outer turrets each side defends, by lane.
const TURRETS = {Top: {blue: [8, 38], red: [37, 8]}, Mid: {blue: [38, 62], red: [62, 38]},
  Bot: {blue: [62, 92], red: [92, 62]}};
const RIVER = {blue: [38, 42], red: [62, 58]};
const LANE_PATHS = {
  Top: "M8 70 L8 15 Q8 8 15 8 L70 8",
  Mid: "M27 73 L73 27",
  Bot: "M30 92 L85 92 Q92 92 92 85 L92 30",
};
const ENTRANCE = 2500; // Longer than the last pin's drop and impact ring.
const RIVER_PATH = "M13 15 C24 26 34 36 50 50 S76 74 87 85";
const VERDICT_TONE = {advantage: "gain", "lean-ahead": "gain", "lean-behind": "risk", disadvantage: "enemy"};

const stage = {root: null, entries: [], active: null, popover: null, entered: false, opener: null};

function point([x, y]) {
  return {x, y};
}

// Champions per lane for one side. Unassigned champions fill the open lanes in order.
function lineup(side, actions) {
  const picks = actions.filter(move => move.kind === "pick" && move.side === side && move.id).map(move => move.id);
  const tags = ui.result.analysis?.lanes?.[side] || {};
  const byRole = {};
  for (const id of picks) {
    const role = tags[id]?.role;
    if (role && !byRole[role]) byRole[role] = id;
  }
  const open = ROLES.filter(role => !byRole[role]);
  for (const id of picks) if (!Object.values(byRole).includes(id) && open.length) byRole[open.shift()] = id;
  return byRole;
}

export function riftMarkup() {
  const lanes = Object.entries(LANE_PATHS).map(([lane, d]) =>
    `<path class="rift-lane" data-lane="${lane}" d="${d}"/>`).join("");
  const jungles = Object.entries(JUNGLES).flatMap(([side, spots]) => Object.entries(spots).map(([start, [x, y]]) =>
    `<ellipse class="rift-jungle" data-jungle="${side}-${start}" cx="${x}" cy="${y}" rx="13" ry="13"/>`)).join("");
  const pits = Object.entries(PITS).map(([name, [x, y]]) =>
    `<circle class="rift-pit" data-pit="${name}" cx="${x}" cy="${y}" r="5"/>`).join("");
  return `<div class="rift-scene">
    <div class="rift-plane">
      <div class="rift-art">
        <svg class="rift-fallback" viewBox="0 0 100 100" aria-hidden="true">
          <rect x="3" y="3" width="94" height="94" rx="9"/><path class="fb-lane" d="${LANE_PATHS.Top}"/>
          <path class="fb-lane" d="${LANE_PATHS.Mid}"/><path class="fb-lane" d="${LANE_PATHS.Bot}"/>
          <path class="fb-river" d="${RIVER_PATH}"/><circle class="fb-base blue" cx="9" cy="91" r="11"/>
          <circle class="fb-base red" cx="91" cy="9" r="11"/></svg>
        <img class="rift-image" alt="" decoding="async">
      </div>
      <svg class="rift-overlay" viewBox="0 0 100 100" aria-hidden="true">
        <defs>
          <radialGradient id="riftGlow"><stop offset="0" stop-color="currentColor" stop-opacity=".55"/>
            <stop offset="1" stop-color="currentColor" stop-opacity="0"/></radialGradient>
        </defs>
        <path class="rift-river" d="${RIVER_PATH}"/>
        ${jungles}${lanes}${pits}
        <g class="rift-routes"></g>
      </svg>
      <div class="rift-pins"></div>
    </div>
    <div class="rift-plane rift-top"><div class="rift-spots"></div></div>
  </div>
  <div class="rift-legend" aria-hidden="true"></div>
  <div class="rift-popover" role="dialog" aria-modal="false" aria-labelledby="riftPopoverTitle" hidden></div>
  <p class="rift-hint" aria-hidden="true">Select a marker on the map for details</p>`;
}

function pin(id, side, role, ours, index) {
  const [x, y] = POSITIONS[role][side];
  return `<div class="rift-pin ${side}${ours ? " ours" : ""}" data-x="${x}" data-y="${y}" data-i="${index}"
    data-role="${role}" data-side="${side}" title="${escapeHtml(champName(id) + " · " + role)}">
    <span class="pin-hole"></span>
    <span class="pin-body"><span class="pin-label">${escapeHtml(role === "Support" ? "Sup" : role === "Jungle" ? "Jg" : role)}</span>
    <span class="pin-head"><span class="pin-face">${portrait(id)}</span></span><span class="pin-needle"></span></span></div>`;
}

// Where a card sits on the map, and which parts of the map it lights up.
function anchor(map, ourSide) {
  if (!map) return null;
  const side = map.side === "theirs" ? other(ourSide) : ourSide;
  const regions = [];
  const routes = [];
  let at;
  if (map.kind === "lane" && HUBS[map.lane]) {
    at = HUBS[map.lane];
    regions.push(`[data-lane="${map.lane}"]`);
  } else if (map.kind === "jungle") {
    const start = JUNGLES[side][map.start] ? map.start : null;
    at = start ? JUNGLES[side][start] : POSITIONS.Jungle[side];
    if (start) regions.push(`[data-jungle="${side}-${start}"]`);
    if (map.firstLane && POSITIONS[map.firstLane]) {
      routes.push([at, POSITIONS[map.firstLane][side]]);
      if (LANE_PATHS[map.firstLane]) regions.push(`[data-lane="${map.firstLane}"]`);
    }
  } else if (map.kind === "roam") {
    const to = POSITIONS[map.to] && LANE_PATHS[map.to] ? map.to : "Mid";
    at = POSITIONS.Support[side];
    routes.push([at, POSITIONS[to][side]]);
    regions.push('[data-lane="Bot"]', `[data-lane="${to}"]`);
  } else if (map.kind === "objective") {
    if (PITS[map.objective]) {
      at = PITS[map.objective];
      regions.push(`[data-pit="${map.objective}"]`);
    } else if (TURRETS[map.lane]) {
      at = TURRETS[map.lane][other(side)];
      regions.push(`[data-lane="${map.lane}"]`);
    }
  } else if (map.kind === "vision") {
    if (map.spot === "jungle") {
      at = JUNGLES[other(side)].top;
      regions.push(`[data-jungle="${other(side)}-top"]`, `[data-jungle="${other(side)}-bot"]`);
    } else {
      at = RIVER[side];
      regions.push(".rift-river", '[data-pit="dragon"]', '[data-pit="baron"]');
    }
  }
  return at ? {at, regions, routes} : null;
}

// Spread spots that land on the same point so every marker stays clickable.
function spread(entries) {
  const groups = new Map();
  for (const entry of entries) {
    const key = entry.place.at.join(",");
    groups.set(key, [...(groups.get(key) || []), entry]);
  }
  for (const group of groups.values()) {
    if (group.length < 2) continue;
    group.forEach((entry, i) => {
      const angle = (i / group.length) * Math.PI * 2 - Math.PI / 4;
      const [x, y] = entry.place.at;
      entry.place = {...entry.place, at: [x + Math.cos(angle) * 5, y + Math.sin(angle) * 5]};
    });
  }
}

function routePath([[x1, y1], [x2, y2]]) {
  const mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
  // Bow the route slightly so it reads as a path rather than a ruler line.
  const nx = -(y2 - y1) * .18, ny = (x2 - x1) * .18;
  return `M${x1} ${y1} Q${mx + nx} ${my + ny} ${x2} ${y2}`;
}

export function mapImage() {
  return ui.patch ? CDN + "/cdn/" + encodeURIComponent(ui.patch) + "/img/map/map11.png" : "";
}

/**
 * entries: [{id, title, tone, html, map}] in panel order. The panel cards carry data-spot=id.
 * focus: "ours" | "theirs" | "both" | "none" decides which team's champions stand out.
 */
export function renderRift(root, {entries, focus, laneVerdicts, ourSide, actions, tab}) {
  if (stage.root !== root) resizing.observe(root);
  stage.root = root;
  closePopover();
  const scene = root.querySelector(".rift-scene");
  scene.dataset.tab = tab;
  scene.dataset.focus = focus;
  const image = root.querySelector(".rift-image");
  const source = mapImage();
  if (!source || failedImages.has(source)) scene.classList.add("no-art");
  else if (image.getAttribute("src") !== source) {
    image.onerror = () => { failedImages.add(source); scene.classList.add("no-art"); };
    image.onload = () => scene.classList.remove("no-art");
    image.src = source;
  }
  // Team champions, ours highlighted.
  let index = 0;
  const pins = [ourSide, other(ourSide)].map(side =>
    Object.entries(lineup(side, actions)).map(([role, id]) => pin(id, side, role, side === ourSide, index++)).join("")).join("");
  // Keep the pins between tabs, so portraits never reload.
  if (stage.pins !== pins) {
    stage.pins = pins;
    root.querySelector(".rift-pins").innerHTML = pins;
  }
  // Lane colors for the lane tab, everything else neutral.
  for (const path of root.querySelectorAll(".rift-lane")) {
    path.dataset.tone = laneVerdicts?.[path.dataset.lane] ? VERDICT_TONE[laneVerdicts[path.dataset.lane]] || "quiet" : "";
  }
  stage.entries = entries.map(entry => ({...entry, place: anchor(entry.map, ourSide)})).filter(entry => entry.place);
  spread(stage.entries);
  root.querySelector(".rift-spots").innerHTML = stage.entries.map((entry, i) => {
    const [x, y] = entry.place.at;
    return `<button type="button" class="rift-spot" data-spot="${escapeHtml(entry.id)}" data-tone="${escapeHtml(entry.tone || "info")}"
      data-x="${x}" data-y="${y}" data-i="${i}" aria-label="${escapeHtml(entry.title)}"><span class="spot-ring"></span>
      <span class="spot-core">${escapeHtml(entry.badge || String(i + 1))}</span></button>`;
  }).join("");
  root.querySelector(".rift-routes").innerHTML = stage.entries.flatMap(entry => entry.place.routes.map(route => {
    const attributes = `data-route="${escapeHtml(entry.id)}" data-tone="${escapeHtml(entry.tone || "info")}"`;
    const [x, y] = route[1];
    return `<path class="rift-route" ${attributes} d="${routePath(route)}"/>`
      + `<circle class="rift-route-end" ${attributes} cx="${x}" cy="${y}" r="1.6"/>`;
  })).join("");
  // The page's CSP blocks inline style attributes, so positions go through the CSSOM.
  for (const element of root.querySelectorAll(".rift-pin, .rift-spot")) {
    for (const key of ["x", "y", "i"]) element.style.setProperty("--" + key, element.dataset[key]);
  }
  arrangeSpots();
  root.querySelector(".rift-hint").hidden = !stage.entries.length;
  const {team, opponent} = ui.result.state.config;
  root.querySelector(".rift-legend").innerHTML = [[ourSide, team + " · us"], [other(ourSide), opponent]]
    .map(([side, name]) => `<span class="${side}"><i></i>${escapeHtml(name)}<small>${side}</small></span>`).join("");
  // The map sweeps in once per opening; tab changes only swap the highlights.
  if (!stage.entered) {
    stage.entered = true;
    scene.classList.remove("is-entering");
    void scene.offsetWidth;
    scene.classList.add("is-entering");
    // Pins drawn later, for a changed lineup, must not drop in again.
    window.clearTimeout(stage.entrance);
    stage.entrance = window.setTimeout(() => scene.classList.remove("is-entering"), ENTRANCE);
  }
}

const LIFTS = [20, 46, 72, 98]; // Stem heights in pixels.
const SHIFTS = [[0, 0], ...[4, 8].flatMap(radius => Array.from({length: 8}, (_, i) =>
  [Math.cos(i * Math.PI / 4) * radius, Math.sin(i * Math.PI / 4) * radius]))];

const overlap = (a, b) => Math.max(0, Math.min(a.right, b.right) - Math.max(a.left, b.left))
  * Math.max(0, Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top));

// Where a map point lands in the stage at rest, with the same tilt, spin and perspective as the stylesheet.
function projector(root) {
  const {clientWidth: width, clientHeight: height} = root;
  const size = root.querySelector(".rift-plane").offsetWidth;
  const style = getComputedStyle(root);
  const angle = name => parseFloat(style.getPropertyValue(name)) * Math.PI / 180;
  const tilt = angle("--tilt"), spin = angle("--spin");
  const eye = -.28 * height;
  return ([mapX, mapY]) => {
    const x = (mapX - 50) / 100 * size, y = (mapY - 50) / 100 * size;
    const depth = x * Math.sin(spin) + y * Math.cos(spin);
    const scale = 1400 / (1400 - depth * Math.sin(tilt));
    return {x: width / 2 + (x * Math.cos(spin) - y * Math.sin(spin)) * scale,
      y: height / 2 + eye + (depth * Math.cos(tilt) + .01 * height - eye) * scale, scale};
  };
}

// Give each marker the shortest stem and smallest shift that keep it off the champions and the other markers.
function arrangeSpots() {
  const root = stage.root;
  if (!root?.clientWidth || !stage.entries.length) return;
  const project = projector(root);
  const head = Math.min(46, Math.max(26, Math.min(root.clientWidth, root.clientHeight) * .074));
  const pins = [...root.querySelectorAll(".rift-pin")].map(element => {
    const {x, y, scale} = project([Number(element.dataset.x), Number(element.dataset.y)]);
    const half = Math.max(head / 2, 18) * scale;
    return {left: x - half, right: x + half, top: y - (head * 1.29 + 20) * scale, bottom: y};
  });
  const legend = root.querySelector(".rift-legend");
  const corner = {left: 0, top: 0, right: legend.offsetLeft + legend.offsetWidth, bottom: legend.offsetTop + legend.offsetHeight};
  const choices = stage.entries.map(entry => SHIFTS.flatMap(([dx, dy]) => {
    const at = [entry.place.at[0] + dx, entry.place.at[1] + dy];
    const {x, y, scale} = project(at);
    return LIFTS.map(lift => {
      const core = {left: x - 19 * scale, right: x + 19 * scale, top: y - (lift + 35) * scale, bottom: y - (lift - 3) * scale};
      const stem = {left: x - 1, right: x + 1, top: core.bottom, bottom: y};
      const outside = core.left < 4 || core.right > root.clientWidth - 4 || core.top < 4;
      const cost = (lift - LIFTS[0]) * 1.5 + Math.hypot(dx, dy) * 12 + (outside ? 1e5 : 0) + overlap(core, corner)
        + pins.reduce((sum, pin) => sum + overlap(core, pin) + overlap(stem, pin), 0);
      return {at, lift, core, cost};
    });
  }));
  const chosen = choices.map(options => options[0]);
  // The second pass lets early markers react to later ones.
  for (let pass = 0; pass < 2; pass++) {
    for (const [i, options] of choices.entries()) {
      const others = chosen.filter((_, j) => j !== i && (pass || j < i));
      const total = option => option.cost + others.reduce((sum, other) => sum + 2 * overlap(option.core, other.core), 0);
      chosen[i] = options.reduce((best, option) => total(option) < total(best) ? option : best);
    }
  }
  for (const [i, element] of [...root.querySelectorAll(".rift-spot")].entries()) {
    element.style.setProperty("--x", chosen[i].at[0]);
    element.style.setProperty("--y", chosen[i].at[1]);
    element.style.setProperty("--lift", chosen[i].lift + "px");
  }
}

// The plan renders before its dialog shows, so the markers are arranged once the stage has a size.
const resizing = new ResizeObserver(arrangeSpots);

export function resetRift() {
  stage.entered = false;
  closePopover();
}

export function highlight(id) {
  if (!stage.root) return;
  stage.active = id;
  const entry = stage.entries.find(row => row.id === id);
  const scene = stage.root.querySelector(".rift-scene");
  for (const element of scene.querySelectorAll(".is-lit")) element.classList.remove("is-lit");
  scene.classList.toggle("has-focus", Boolean(entry));
  if (!entry) return;
  for (const selector of entry.place.regions) {
    for (const element of scene.querySelectorAll(selector)) {
      element.classList.add("is-lit");
      element.dataset.litTone = entry.tone || "info";
    }
  }
  for (const element of scene.querySelectorAll(`[data-spot="${CSS.escape(id)}"], [data-route="${CSS.escape(id)}"]`)) {
    element.classList.add("is-lit");
  }
}

export function openPopover(id, {focusPanel} = {}) {
  const entry = stage.entries.find(row => row.id === id);
  const popover = stage.root?.querySelector(".rift-popover");
  if (!entry || !popover) return;
  highlight(id);
  if (focusPanel) stage.opener = document.activeElement;
  const spot = stage.root.querySelector(`.rift-spot[data-spot="${CSS.escape(id)}"]`);
  popover.innerHTML = `<button type="button" class="glass-close" aria-label="Close details">×</button>
    <div class="glass-sheen" aria-hidden="true"></div>
    <div class="glass-content" data-tone="${escapeHtml(entry.tone || "info")}">
      <p class="glass-kicker">${escapeHtml(entry.kicker || "")}</p>
      <h3 id="riftPopoverTitle">${escapeHtml(entry.title)}</h3>${entry.html}</div>`;
  popover.hidden = false;
  stage.popover = id;
  // Place the glass card beside the marker, kept inside the stage.
  const bounds = stage.root.getBoundingClientRect();
  const mark = spot.getBoundingClientRect();
  const compact = bounds.width < 560;
  // Narrow stages show the glass card as a sheet across the map instead of beside the marker.
  const width = compact ? bounds.width - 24 : Math.min(340, bounds.width - 24);
  popover.style.width = width + "px";
  const height = popover.offsetHeight;
  const cx = mark.left + mark.width / 2 - bounds.left;
  const cy = mark.top + mark.height / 2 - bounds.top;
  const right = !compact && cx + 26 + width <= bounds.width - 12;
  const left = compact ? 12 : right ? cx + 26 : Math.max(12, cx - 26 - width);
  const top = compact ? Math.max(12, bounds.height - height - 12)
    : Math.min(Math.max(12, cy - height / 2), Math.max(12, bounds.height - height - 12));
  Object.assign(popover.style, {left: left + "px", top: top + "px"});
  popover.dataset.from = right ? "left" : "right";
  popover.classList.remove("is-open");
  void popover.offsetWidth;
  popover.classList.add("is-open");
  if (focusPanel) popover.querySelector(".glass-close").focus({preventScroll: true});
}

export function closePopover() {
  const popover = stage.root?.querySelector(".rift-popover");
  if (!popover || popover.hidden) return false;
  const hadFocus = popover.contains(document.activeElement);
  popover.hidden = true;
  popover.classList.remove("is-open");
  stage.popover = null;
  highlight(null);
  // Return keyboard focus to the card that opened the details.
  const opener = stage.opener;
  stage.opener = null;
  if (hadFocus && opener?.isConnected) opener.focus({preventScroll: true});
  return true;
}

export function popoverOpen() {
  return Boolean(stage.popover);
}
