// Match prep opens by itself on a new series, so that close flies into the button that opens it again.
// Later closes, and every other tool, close without motion.
import {$} from "./shared.mjs";

const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
const LONGEST_FLIGHT = 1000; // Lands anyway if the browser pauses the .docked transition.
const HINT = 1800; // Matches the dock-hint animation.

function onScreen(element) {
  if (!element || getComputedStyle(element).visibility === "hidden") return false;
  const rect = element.getBoundingClientRect();
  return rect.width > 0 && rect.right > 0 && rect.left < window.innerWidth
    && rect.bottom > 0 && rect.top < window.innerHeight;
}

// Resolves once the closing transition is over. Ending it early would show the dialog at full size for a frame.
async function flight(dialog) {
  const animations = dialog.getAnimations();
  await Promise.race([Promise.allSettled(animations.map(animation => animation.finished)),
    new Promise(resolve => window.setTimeout(resolve, LONGEST_FLIGHT))]);
  for (const animation of animations) animation.finish();
}

// Offsets ignore any animation still running on the dialog.
function aim(dialog, target) {
  const to = (target.querySelector(".dock-icon") || target).getBoundingClientRect();
  dialog.style.setProperty("--dock-x", to.left + to.width / 2 - dialog.offsetLeft - dialog.offsetWidth / 2 + "px");
  dialog.style.setProperty("--dock-y", to.top + to.height / 2 - dialog.offsetTop - dialog.offsetHeight / 2 + "px");
  dialog.style.setProperty("--dock-scale", String(Math.max(to.width / dialog.offsetWidth, .02)));
}

export function dockNextClose(dialog, button) {
  dialog.classList.add("docked");
  // Watching the attribute covers every way to close: ×, Escape or code.
  const observer = new MutationObserver(async () => {
    if (dialog.open) return;
    observer.disconnect();
    // On phones the dock sits inside the closed Games menu, so the menu's button stands in for it.
    const target = [button, $("#seriesMenuButton")].find(onScreen);
    if (target && !reducedMotion.matches) {
      aim(dialog, target);
      await flight(dialog);
    }
    dialog.classList.remove("docked");
    if (!target) return;
    target.classList.add("dock-landed");
    window.setTimeout(() => target.classList.remove("dock-landed"), HINT);
  });
  observer.observe(dialog, {attributeFilter: ["open"]});
}
