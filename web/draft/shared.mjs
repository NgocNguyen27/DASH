export const $ = (query) => document.querySelector(query);
export const ui = {
  initial: null, result: null, champions: [], catalog: new Map(), grid: {games: 0, teams: []}, teams: new Map(),
  role: "All", busy: false,
};
// Image URLs that failed to load once. Later renders show initials instead of requesting them again.
export const failedImages = new Set();

export function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, match => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[match]);
}

export function titleCase(value) {
  return value[0].toUpperCase() + value.slice(1);
}

export function normalize(value) {
  return value.toLowerCase().replace(/[^a-z0-9]/g, "");
}

// Short messages appear as toasts at the bottom of the screen and fade away on their own.
// Calling it with no message does nothing: toasts dismiss themselves.
export function showNotice(message = "", status = "warning", action = null) {
  if (!message) return;
  let stack = $("#toasts");
  if (!stack) {
    stack = document.createElement("div");
    stack.id = "toasts";
    stack.className = "toast-stack";
    stack.setAttribute("role", "status");
    stack.setAttribute("aria-live", "polite");
    document.body.append(stack);
  }
  // Keep a dialog's toasts visible above its backdrop.
  const host = document.querySelector("dialog[open]") || document.body;
  if (stack.parentElement !== host) host.append(stack);
  const same = [...stack.children].find(toast => toast.dataset.message === message && !toast.classList.contains("leaving"));
  const toast = same || document.createElement("div");
  if (!same) {
    toast.className = "toast";
    toast.dataset.message = message;
    toast.dataset.status = status;
    toast.innerHTML = '<span class="toast-dot" aria-hidden="true"></span><span class="toast-text"></span>';
    toast.querySelector(".toast-text").textContent = message;
    if (action) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "toast-action";
      button.textContent = action.label;
      button.addEventListener("click", () => { dismiss(toast); action.run(); });
      toast.append(button);
    }
    const close = document.createElement("button");
    close.type = "button";
    close.className = "toast-close";
    close.setAttribute("aria-label", "Dismiss");
    close.textContent = "×";
    close.addEventListener("click", () => dismiss(toast));
    toast.append(close);
    stack.append(toast);
    // Keep three visible. Dismissed toasts stay in the DOM while they fade, so count only the live ones.
    const live = [...stack.children].filter(item => !item.classList.contains("leaving"));
    for (const extra of live.slice(0, Math.max(0, live.length - 3))) dismiss(extra);
  }
  window.clearTimeout(Number(toast.dataset.timer));
  const life = action ? 10000 : status === "info" ? 3200 : 6000;
  toast.dataset.timer = String(window.setTimeout(() => dismiss(toast), life));
}

function dismiss(toast) {
  if (!toast || toast.classList.contains("leaving")) return;
  window.clearTimeout(Number(toast.dataset.timer));
  toast.classList.add("leaving");
  const done = () => toast.remove();
  toast.addEventListener("animationend", done, {once: true});
  window.setTimeout(done, 400);
}

export function champName(id) {
  return ui.catalog.get(id)?.name || id || "No ban";
}

export function portrait(id) {
  const row = ui.catalog.get(id);
  const label = champName(id);
  if (row?.image && !failedImages.has(row.image)) return '<img src="' + escapeHtml(row.image) + '" alt="" loading="lazy" decoding="async" data-initial="' + escapeHtml(label.slice(0,2)) + '">';
  return '<span class="initial">' + escapeHtml(label.slice(0,2)) + "</span>";
}

export function teamLogo(name) {
  const words = name.trim().split(/\s+/);
  const initials = words.length > 1
    ? words.slice(0, 2).map(word => Array.from(word)[0]).join("")
    : Array.from(words[0]).slice(0, 2).join("");
  const logo = ui.teams.get(name.toLowerCase())?.logo;
  const mark = logo && !failedImages.has(logo)
    ? '<img src="' + escapeHtml(logo) + '" alt="" decoding="async" data-initial="' + escapeHtml(initials) + '">'
    : '<span class="initial">' + escapeHtml(initials || "–") + '</span>';
  return '<span class="team-logo" aria-hidden="true">' + mark + '</span>';
}

export function roleIcon(role, hint) {
  return '<img class="role-icon" src="/roles/' + escapeHtml(role.toLowerCase())
    + '.png" alt="" title="' + escapeHtml(hint) + '">';
}

export function signedPoints(value, digits = 1) {
  return (value > 0 ? "+" : value < 0 ? "−" : "") + Math.abs(value).toFixed(digits);
}

export function canApply(action, id) {
  const next = ui.result?.next;
  return !ui.busy && action && next && action.side === next.side && action.kind === next.kind
    && action.phase === next.phase && (!id || !ui.result.blocked[id]);
}
