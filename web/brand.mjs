// The sign-in title unfolds DASH into "Draft Analytics & Scouting Hub" and folds it back, on a loop.
// Each frame sets plain sizes and colors, so the browser never has to clip half-transitioned text.
const HOLD_DASH = 10000, HOLD_FULL = 3600, MOVE = 1500, FIRST_DELAY = 2200;
const SPACE = .27, STAGGER = .05;

const clamp = value => Math.min(1, Math.max(0, value));
const ease = value => value < .5 ? 4 * value ** 3 : 1 - (-2 * value + 2) ** 3 / 2;
const phase = (progress, start, length) => ease(clamp((progress - start) / length));

export function startTitleMotion() {
  const title = document.querySelector(".dash-title");
  if (!title || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const screen = document.querySelector("#accountScreen");
  const words = [...title.querySelectorAll(".dash-word")];
  const rests = words.map(word => word.querySelector(".dash-rest"));
  const blue = getComputedStyle(document.documentElement).getPropertyValue("--blue").trim() || "#75bdff";
  let widths = [], large = 0, small = 0, progress = 0;

  // Each word's hidden letters in em, and the unfolded font size that fits the column.
  function measure() {
    render(0);
    title.classList.add("is-measuring");
    large = parseFloat(getComputedStyle(title).fontSize);
    widths = rests.map(rest => rest.scrollWidth / large);
    const range = document.createRange();
    range.selectNodeContents(title);
    const full = range.getBoundingClientRect().width / large;
    title.classList.remove("is-measuring");
    if (!full || !title.clientWidth) return false;
    small = Math.min(large * .46, title.clientWidth / full * .97);
    return true;
  }

  // 0 shows DASH and 1 the full name. Unfolding shrinks DASH, then opens the words, then colors them in;
  // folding plays the same steps backwards.
  function render(value) {
    progress = value;
    const shrink = phase(value, 0, .38);
    title.style.fontSize = value && large ? large + (small - large) * shrink + "px" : "";
    words.forEach((word, index) => {
      const open = phase(value, .32 + index * STAGGER, .42);
      const color = phase(value, .38 + index * STAGGER, .32);
      const rest = rests[index];
      rest.style.width = (widths[index] || 0) * open + "em";
      rest.style.visibility = open ? "visible" : "hidden";
      rest.firstElementChild.style.color = `color-mix(in srgb, ${blue} ${Math.round(color * 100)}%, transparent)`;
      if (index) word.style.marginLeft = SPACE * open + "em";
    });
  }

  function animate(target, done) {
    const from = progress, start = performance.now();
    const step = now => {
      const t = clamp((now - start) / MOVE);
      render(from + (target - from) * t);
      if (t < 1) requestAnimationFrame(step);
      else done();
    };
    requestAnimationFrame(step);
  }

  function cycle() {
    const visible = !document.hidden && screen && !screen.hidden;
    if (!visible || !measure()) {
      render(0);
      window.setTimeout(cycle, HOLD_DASH);
      return;
    }
    animate(1, () => window.setTimeout(() => animate(0, () => window.setTimeout(cycle, HOLD_DASH)), HOLD_FULL));
  }

  window.addEventListener("resize", () => { if (!progress) measure(); });
  (document.fonts?.ready || Promise.resolve()).then(() => window.setTimeout(cycle, FIRST_DELAY));
}
