import {$, champName, escapeHtml, portrait, showNotice, teamLogo, ui} from "./draft/shared.mjs";
import {openSettings} from "./draft/settings.mjs";
import {offerTour} from "./draft/tour.mjs";
import {markPrepForNewSeries} from "./draft/prep.mjs";

const TRASH_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="M4 7h16M10 11v6M14 11v6'
  + 'M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3"/></svg>';

function showScreen(name) {
  toggleSeriesMenu(false);
  $("#appHeader").hidden = name === "account";
  $("#headerTitle").textContent = name === "draft" ? "Draft workspace" : "DASH";
  $("#draftBreadcrumb").hidden = name !== "draft";
  for (const screen of ["account", "series", "draft"]) $("#" + screen + "Screen").hidden = screen !== name;
  if (name === "draft") offerTour();
}

const compactWorkspace = window.matchMedia("(max-width: 720px)");

function toggleSeriesMenu(open, restoreFocus = false) {
  const button = $("#seriesMenuButton");
  $("#seriesSidebar").classList.toggle("is-open", open);
  $("#seriesMenuBackdrop").hidden = !open;
  $(".series-board").inert = open;
  button.setAttribute("aria-expanded", String(open));
  if (open) $("#seriesGamesTitle").focus();
  else if (restoreFocus) button.focus();
}

$("#seriesMenuButton").addEventListener("click", event => {
  toggleSeriesMenu(event.currentTarget.getAttribute("aria-expanded") === "false", true);
});
$("#seriesMenuBackdrop").addEventListener("click", () => toggleSeriesMenu(false, true));
compactWorkspace.addEventListener("change", () => toggleSeriesMenu(false));
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && !document.querySelector("dialog[open]") && $("#seriesSidebar").classList.contains("is-open")) {
    toggleSeriesMenu(false, true);
  }
});

const seriesDate = new Intl.DateTimeFormat("en-GB", {dateStyle: "medium"});
const draftRoute = /^\/series\/([A-Za-z0-9_-]{22})$/;

window.addEventListener("pageshow", event => {
  // Returning from a saved browser snapshot should also refresh series progress and session state.
  if (event.persisted) window.location.reload();
});

export function bindSeries(api, mountDraft) {
  let working = false;

  function showAccount(user) {
    $("#accountName").textContent = user || "";
    $("#accountIdentity").hidden = $("#signOutButton").hidden = !user;
    if (!user) showScreen("account");
  }

  async function showLibrary() {
    showScreen("series");
    const list = $("#seriesList");
    const loading = $("#seriesLoading");
    $("#seriesError").textContent = "";
    list.replaceChildren();
    list.setAttribute("aria-busy", "true");
    loading.hidden = false;
    let series;
    try {
      ({series} = await api("/api/series"));
    } finally {
      loading.hidden = true;
      list.removeAttribute("aria-busy");
    }
    if (!series.length) {
      list.textContent = "Create a series to start your first draft.";
      return;
    }
    list.replaceChildren(...series.map((row, index) => {
      const item = document.createElement("article");
      item.className = "card series-list-item";
      item.style.setProperty("--entry-delay", Math.min(index, 10) * 160 + "ms");
      const date = seriesDate.format(new Date(row.created));
      item.innerHTML = `<div class="series-list-info"><h2 class="series-matchup">
          <span class="series-team">${teamLogo(row.team)}<span>${escapeHtml(row.team)}</span></span>
          <span class="series-versus">vs</span>
          <span class="series-team">${teamLogo(row.opponent)}<span>${escapeHtml(row.opponent)}</span></span>
        </h2><p>${escapeHtml(date)} · Best of ${row.format} · ${row.wins.us}–${row.wins.them}</p></div>
        <div class="series-list-actions"><span class="series-phase">${escapeHtml(row.phase)}</span>
        <a class="button subtle" href="/series/${encodeURIComponent(row.id)}">${row.phase === "Series complete" ? "Review" : "Continue"}</a>
        <button type="button" class="series-delete" data-delete-series="${escapeHtml(row.id)}"
          aria-label="Delete series ${escapeHtml(row.team)} vs ${escapeHtml(row.opponent)}" title="Delete series">${TRASH_ICON}</button></div>`;
      item.dataset.series = row.id;
      // A focused card shows at once. The class stays, because losing focus must not replay the entry animation.
      item.addEventListener("focusin", () => item.classList.add("arrived"), {once: true});
      return item;
    }));
  }

  // Lets run() report draft-screen errors as toasts through the same textContent interface.
  const toastTarget = {id: "toast", hidden: true, set textContent(message) { if (message) showNotice(message); }};

  async function run(task, errorElement, pendingButton, pendingLabel) {
    if (working || ui.busy) return;
    working = true;
    const controls = document.querySelectorAll(".account-buttons button, #signOutButton, #saveSettings");
    const originalLabel = pendingButton?.textContent;
    if (pendingButton) {
      pendingButton.textContent = pendingLabel;
      pendingButton.classList.add("button-pending");
    }
    controls.forEach(button => { button.disabled = true; });
    errorElement.textContent = "";
    try {
      await task();
    } catch (error) {
      errorElement.textContent = error.message;
      errorElement.hidden = false;
      if (error.status === 401 && errorElement.id !== "accountError") {
        $("#accountError").textContent = error.message;
        $("#settingsDialog").close();
        showAccount(null);
      }
    } finally {
      working = false;
      controls.forEach(button => { button.disabled = false; });
      if (pendingButton) {
        pendingButton.textContent = originalLabel;
        pendingButton.classList.remove("button-pending");
      }
    }
  }

  async function showDestination() {
    const match = draftRoute.exec(window.location.pathname);
    if (match) {
      try {
        const result = await api("/api/series/open", {id: match[1]});
        showScreen("draft");
        mountDraft(result);
        return;
      } catch (error) {
        if (error.status !== 404) throw error;
        window.history.replaceState(null, "", "/series");
        await showLibrary();
        $("#seriesError").textContent = error.message;
        return;
      }
    }
    if (window.location.pathname !== "/series") window.history.replaceState(null, "", "/series");
    await showLibrary();
  }

  $("#accountForm").addEventListener("submit", event => {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = Object.fromEntries(new FormData(form));
    run(async () => {
      const {user} = await api("/api/account/login", fields);
      form.reset();
      showAccount(user);
      await showDestination();
    }, $("#accountError"), $("#signInButton"), "Signing in…");
  });
  $("#signOutButton").addEventListener("click", () => run(async () => {
    await api("/api/account/logout", {});
    window.location.replace("/");
  }, $("#draftScreen").hidden ? $("#seriesError") : toastTarget, $("#signOutButton"), "Signing out…"));
  $("#seriesList").addEventListener("click", async event => {
    const button = event.target.closest("[data-delete-series]");
    if (!button || button.disabled || working) return;
    const item = button.closest(".series-list-item");
    const name = item.querySelector(".series-matchup")?.textContent.replace(/\s+/g, " ").trim() || "this series";
    if (!window.confirm("Delete " + name + "? It will no longer appear in My series.")) return;
    button.disabled = true;
    try {
      await api("/api/series/delete", {id: button.dataset.deleteSeries});
    } catch (error) {
      button.disabled = false;
      $("#seriesError").textContent = error.message;
      if (error.status === 401) showAccount(null);
      return;
    }
    showNotice("Series deleted.", "info");
    const done = () => {
      if (!item.isConnected) return;
      item.remove();
      if (!$("#seriesList").querySelector(".series-list-item")) {
        $("#seriesList").textContent = "Create a series to start your first draft.";
      }
    };
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return done();
    // Fade the card out, then let the list close the gap.
    const height = item.offsetHeight;
    item.animate([{opacity: 1, transform: "none", height: height + "px"},
      {opacity: 0, transform: "translateX(24px) scale(.97)", height: height + "px", offset: .55},
      {opacity: 0, transform: "translateX(24px) scale(.97)", height: "0px", marginBottom: "0px", paddingBlock: "0px"}],
      {duration: 460, easing: "cubic-bezier(.4,0,.2,1)"}).finished.then(done, done);
    // A hidden tab does not advance animations; make sure the card still goes.
    window.setTimeout(done, 520);
  });
  $("#createSeries").addEventListener("click", () => {
    if (!working && ui.initial) openSettings(ui.initial.state.config, true);
  });

  return {
    async start() {
      const {user} = await api("/api/account");
      showAccount(user);
      if (user) await showDestination();
    },
    create(config) {
      run(async () => {
        const result = await api("/api/series/create", {config});
        markPrepForNewSeries();
        window.location.assign("/series/" + encodeURIComponent(result.seriesId));
      }, $("#settingsError"), $("#saveSettings"), "Starting…");
    },
    expired(message) {
      for (const dialog of document.querySelectorAll("dialog[open]")) dialog.close();
      $("#accountError").textContent = message;
      showAccount(null);
    },
  };
}

export function renderSeriesGames() {
  const {state, finished, choiceTurn, next} = ui.result;
  const {games, config} = state;
  const labels = ["First bans", "First picks", "Second bans", "Final picks"];
  const status = choiceTurn ? "Right of Choice" : next ? labels[next.phase - 1] : "Awaiting result";
  const progress = Array.from({length: config.format}, (_, index) => {
    const game = games[index];
    const number = index + 1;
    if (game) {
      const winner = game.winner === "us" ? config.team : config.opponent;
      const label = "Game " + number + " · " + winner + " won";
      return `<li class="series-step is-complete"><button type="button" class="series-step-node" data-game="${index}"
        title="${escapeHtml(label)}" aria-label="${escapeHtml(label)}">${teamLogo(winner)}</button>
        <div class="series-step-copy"><strong>Game ${number}</strong><small>${escapeHtml(winner)} won</small></div></li>`;
    }
    const current = index === games.length && !finished;
    const detail = current ? status : finished ? "Not played" : "";
    const label = "Game " + number + (detail ? " · " + detail : "");
    return `<li class="series-step ${current ? "is-current" : ""}" ${current ? 'aria-current="step"' : ""}
      aria-label="${escapeHtml(label)}" title="${escapeHtml(label)}">
      <span class="series-step-node" aria-hidden="true">${number}</span>
      <div class="series-step-copy"><strong>Game ${number}</strong>${detail ? "<small>" + escapeHtml(detail) + "</small>" : ""}</div></li>`;
  }).join("");
  $("#seriesGames").innerHTML = '<ol class="series-progress">' + progress + '</ol>'
    + (finished ? '<p class="sample">Series complete</p>' : "");
}

$("#seriesGames").addEventListener("click", event => {
  const button = event.target.closest("[data-game]");
  if (!button) return;
  const index = Number(button.dataset.game);
  const {config, games} = ui.result.state;
  const game = games[index];
  $("#historyTitle").textContent = "Game " + (index + 1);
  $("#historySubtitle").textContent = (game.winner === "us" ? config.team : config.opponent) + " won";
  $("#historyBody").innerHTML = ["pick", "ban"].map(kind => `<section><h3>${kind === "pick" ? "Picks" : "Bans"}</h3>
    <div class="history-teams">${[game.side, game.side === "blue" ? "red" : "blue"].map(side => {
      const team = side === game.side ? config.team : config.opponent;
      const moves = game.actions.filter(action => action.kind === kind && action.side === side);
      return `<div><strong>${escapeHtml(team)} · ${side}</strong><ul>${moves.map(move => `<li>
        ${move.id ? '<span class="rec-portrait" aria-hidden="true">' + portrait(move.id) + '</span>' : ""}
        <span>${escapeHtml(move.id ? champName(move.id) : "Skipped")}</span></li>`).join("")}</ul></div>`;
    }).join("")}</div></section>`).join("");
  $("#historyDialog").showModal();
});
