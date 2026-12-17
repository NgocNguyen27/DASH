import {$, champName, escapeHtml, portrait, teamLogo, ui} from "./draft/shared.mjs";
import {openSettings} from "./draft/settings.mjs";

function showScreen(name) {
  toggleSeriesMenu(false);
  $("#appHeader").hidden = name === "account";
  $("#headerTitle").textContent = name === "draft" ? "Draft workspace" : "Draft Room";
  $("#draftBreadcrumb").hidden = name !== "draft";
  for (const screen of ["account", "series", "draft"]) $("#" + screen + "Screen").hidden = screen !== name;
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
        <a class="button subtle" href="/series/${encodeURIComponent(row.id)}">${row.phase === "Series complete" ? "Review" : "Continue"}</a></div>`;
      return item;
    }));
  }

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
  }, $("#draftScreen").hidden ? $("#seriesError") : $("#notice"), $("#signOutButton"), "Signing out…"));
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
