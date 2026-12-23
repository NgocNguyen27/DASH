"""Run the DASH web app with python app.py."""

import argparse
from concurrent.futures import ProcessPoolExecutor
from contextlib import nullcontext
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from multiprocessing import get_context
import os
import re
from secrets import token_urlsafe
import signal
import sqlite3
from threading import Lock
import time
import traceback
from urllib.parse import urlsplit

from draft_room.analysis.coach import analyze, is_explanation_question, local_answer, report
from draft_room.analysis.match_model import MODEL_FILE, load_model
from draft_room.analysis.opinion import evaluate_choice, recommendation_reads
from draft_room.analysis.opponent_report import build_report
from draft_room.analysis.prep import with_practised_roles, with_rosters
from draft_room.analysis.ranking_policy import FINAL_FILE, RANK_FILE, load_final_ranking, load_ranking, with_final
from draft_room.domain.champions import Catalog, COMPOSITION_TRAITS, ROLES
from draft_room.domain.state import chat_moves, default_state, next_move, transition, validate, view
from draft_room.domain.tournament_patches import LCS_PATCHES
from draft_room.grid.history import status
from draft_room.grid.lane_scouting import LANE_FILE, load_roles
from draft_room.grid.macro_scouting import MACRO_FILE, load_macro_scouting
from draft_room.grid.responses import RESPONSE_FILE, load_responses
from draft_room.grid.scouting import SCOUT_FILE, load_scouting
from draft_room.grid.team_directory import team_directory
from draft_room.paths import GRID_DB, ROOT, RUNTIME, STATE
from draft_room.web.openai_api import AccountError, Accounts
from draft_room.web.snapshots import SnapshotError, from_environment
from draft_room.web.accounts import provision
from draft_room.web.library import Library, LibraryError, SESSION_SECONDS

STATIC = ROOT / "web"
COOKIE = "draft_room_session"
LIBRARY_COOKIE = "draft_room_account"
ASSETS = {"/": ("index.html", "text/html"), "/app.mjs": ("app.mjs", "text/javascript"),
          "/favicon.png": ("favicon.png", "image/png"), "/logo.svg": ("logo.svg", "image/svg+xml"),
          "/series.mjs": ("series.mjs", "text/javascript"), "/brand.mjs": ("brand.mjs", "text/javascript"),
          "/styles.css": ("styles.css", "text/css"),
          **{f"/draft/{name}.mjs": (f"draft/{name}.mjs", "text/javascript")
             for name in ("board", "coaching", "dock", "macro", "opinion", "preferences", "prep", "recommendations", "result",
                          "rift", "settings", "shared", "tour")},
          **{f"/roles/{role.lower()}.png": (f"roles/{role.lower()}.png", "image/png") for role in ROLES}}


def saved_champions(saved):
    """Champion ids a stored series refers to."""
    if not isinstance(saved, dict):
        return []
    games = [game for game in saved.get("games") or [] if isinstance(game, dict)]
    actions = [action for group in [saved.get("actions") or [], *[game.get("actions") or [] for game in games]]
               if isinstance(group, list) for action in group if isinstance(action, dict)]
    config = saved.get("config") if isinstance(saved.get("config"), dict) else {}
    readiness, notes = config.get("readiness"), config.get("notes")
    marked = [list(group) for group in readiness.values() if isinstance(group, dict)] if isinstance(readiness, dict) else []
    noted = notes.get("champions") if isinstance(notes, dict) else None
    lists = [config.get("comfort"), config.get("disabled"), config.get("plannedPicks"), *marked, list(noted) if isinstance(noted, dict) else None]
    return ([action.get("id") for action in actions] + [cid for value in lists if isinstance(value, list) for cid in value]
            + [config.get("plannedPick")])  # Saves from before several picks could be protected.


def champion_win_records(appearances):
    records = {}
    for champion, win in appearances:
        if win not in (0, 1):
            continue
        record = records.setdefault(champion, [0, 0])
        record[0] += win
        record[1] += 1
    return records


class SupersededAnalysis(LibraryError):
    """A newer analysis request for the same series arrived while this one waited."""

    def __init__(self):
        super().__init__(409, "A newer analysis request replaced this one.")


class App:
    def __init__(self, origin, offline=False, runtime=RUNTIME, grid_path=GRID_DB, *, state=None,
                 analysis_executor=None, hosts=(), frame_ancestors="", trust_proxy=False):
        self.origin = origin
        self.host = urlsplit(origin).netloc
        # A reverse proxy may forward the public host name; local runs only accept the printed address.
        self.hosts = {self.host, *hosts}
        self.secure = origin.startswith("https://")
        self.frame_ancestors = frame_ancestors
        self.trust_proxy = trust_proxy
        state = runtime if state is None else state
        self.grid_path = grid_path
        self.analysis_executor = analysis_executor
        self.draft_model = load_model(runtime / MODEL_FILE, grid_path)
        self.scouting = load_scouting(runtime / SCOUT_FILE, grid_path)
        self.role_scouting = load_roles(runtime / LANE_FILE, grid_path)
        self.responses = load_responses(runtime / RESPONSE_FILE, grid_path)
        self.macro_scouting = load_macro_scouting(runtime / MACRO_FILE, grid_path)
        self.rank_policies = with_final(load_ranking(runtime / RANK_FILE, grid_path),
                                        load_final_ranking(runtime / FINAL_FILE, grid_path))
        self.catalog = Catalog(runtime / "champions.json")
        self.accounts = Accounts()
        self.library = Library(state / "series.sqlite3")
        self.knowledge = (ROOT / "COACHING.md").read_text(encoding="utf-8")
        # Per-series analysis slots: (owner, id) -> {"lock", "ticket", "users"}. Entries are dropped when unused.
        self._analysis_slots = {}
        self._analysis_guard = Lock()
        if not offline:
            try:
                self.catalog.refresh()
            except (OSError, ValueError, KeyError, IndexError) as error:
                print(f"Data Dragon unavailable ({type(error).__name__}). Using the cached or fallback catalog.")

    def role_data(self, state):
        roles = self.role_scouting or {}
        if state["config"].get("responses") and state["config"]["source"] == "grid" and self.responses:
            model = self.responses if state["config"].get("playerPools", True) else {**self.responses, "pools": {}}
            roles = {**roles, "responses": with_rosters(model, state["config"], self.macro_scouting)}
        return with_practised_roles(roles, state["config"])

    def player_pools(self, state):
        pools = {}
        if state["config"]["source"] == "grid" and self.responses:
            responses = with_rosters(self.responses, state["config"], self.macro_scouting)
            for key in ("team", "opponent"):
                name = state["config"][key].casefold()
                labels = responses.get("rosters", {}).get(name, [])
                profiles = responses.get("profiles", {}).get(name, [])
                pools[key] = [{**(labels[i] if i < len(labels) else {}), "counts": counts,
                               "records": champion_win_records(profiles[i]) if i < len(profiles) else {}}
                              for i, counts in enumerate(responses["pools"].get(name, []))]
        return pools

    def full_state(self, state):
        roles = self.role_data(state)
        analysis = analyze(state, self.catalog, self.grid_path, self.draft_model, self.scouting,
                           self.rank_policies, roles, executor=self.analysis_executor,
                           macro_scouting=self.macro_scouting)
        pools = self.player_pools(state)
        recommendation_reads(state, analysis, self.catalog, self.grid_path, self.scouting, roles, pools)
        return {**view(state, self.catalog), "analysis": analysis, "playerPools": pools,
                "report": report(state, analysis, self.catalog)}

    def opinion(self, state, champion):
        """The engine's read on one champion for the open turn, from the acting team's side."""
        if not isinstance(champion, str) or not champion:
            raise ValueError("Choose a champion from the pool.")
        pools = self.player_pools(state)
        turn = next_move(state)
        if turn and turn["side"] != state["config"]["side"]:
            pools = {"team": pools.get("opponent", []), "opponent": pools.get("team", [])}
        return {"opinion": evaluate_choice(state, champion, self.catalog, self.grid_path, self.draft_model,
                                           self.scouting, self.rank_policies, self.role_data(state), pools)}

    def bootstrap(self, browser, *, setup_only=False):
        initial = default_state()
        initial["config"]["rules"] = "lcs"
        source = status(self.grid_path)
        if source["games"]:
            initial["config"]["source"] = "grid"
        return {"champions": self.catalog.rows, "patch": self.catalog.version, "tournamentPatches": LCS_PATCHES,
                "grid": source, "teamDirectory": team_directory(source["teams"], self.grid_path),
                "auth": self.accounts.status(browser),
                **({"state": initial, "compositionTraits": list(COMPOSITION_TRAITS)}
                   if setup_only else self.full_state(initial))}

    def draft(self, payload, browser):
        state = validate(payload.get("state"), self.catalog)
        op = payload.get("operation") or {}
        text = op.get("text", "")
        if op.get("type") == "chat" and (not isinstance(text, str) or not 0 < len(text.strip()) <= 1500):
            raise ValueError("Enter a message of up to 1,500 characters.")
        action = op.get("type") == "chat" and bool(chat_moves(state, text, self.catalog))
        state = transition(state, op, self.catalog)
        result = self.full_state(state)
        if op.get("type") == "chat":
            result["assistant"] = result["report"] if action else local_answer(text, state, result["analysis"], self.catalog)
            result["assistantMode"] = "Local analysis"
            if not action and op.get("useModel") and not is_explanation_question(text):
                auth = self.accounts.status(browser)
                if auth["ready"]:
                    provider = "OpenAI API"
                    try:
                        result["assistant"] = self.model_answer(browser, text, state, result["analysis"])
                        result["assistantMode"] = provider
                    except (ValueError, KeyError, OSError) as error:
                        result["notice"] = str(error) if isinstance(error, AccountError) else f"{provider} unavailable. Local analysis is shown."
        return result

    def saved_series(self, path, data, owner, browser):
        if path == "/api/series/create":
            state = validate({"config": data["config"]}, self.catalog)
            return {"seriesId": self.library.create(owner, state), "revision": 0}
        key = data["id"]
        saved, revision = self.library.load(owner, key)
        self.catalog.ensure(saved_champions(saved))
        state = validate(saved, self.catalog)
        if path == "/api/series/open":
            return {**view(state, self.catalog), "seriesId": key, "revision": revision}
        if type(data.get("revision")) is not int or data["revision"] != revision:
            raise LibraryError(409, "This series changed in another tab. Reopen it to see the latest draft.")
        if path == "/api/series/analysis":
            return self.series_analysis(owner, key, revision, state)
        if path == "/api/series/report":
            return {"report": build_report(state, self.catalog, self.grid_path, self.macro_scouting)}
        if path == "/api/series/opinion":
            return self.opinion(state, data.get("champion"))
        op = data["operation"]
        if op["type"] == "new-series" or op.get("resetMatchup"):
            raise ValueError("Create a separate series from the series list.")
        if op["type"] == "chat":
            result = self.draft({"state": state, "operation": op}, browser)
        else:
            result = view(transition(state, op, self.catalog), self.catalog)
        if result["state"] != saved:
            revision = self.library.save(owner, key, revision, result["state"])
        return {**result, "seriesId": key, "revision": revision}

    def series_analysis(self, owner, key, revision, state):
        # Analyses are CPU heavy. Run one at a time per series and skip requests that a newer
        # request or a saved change made obsolete while they waited; the browser has already dropped them.
        slot_key = (owner, key)
        with self._analysis_guard:
            slot = self._analysis_slots.setdefault(slot_key, {"lock": Lock(), "ticket": 0, "users": 0})
            slot["ticket"] += 1
            slot["users"] += 1
            ticket = slot["ticket"]
        try:
            with slot["lock"]:
                with self._analysis_guard:
                    superseded = slot["ticket"] != ticket
                if superseded:
                    raise SupersededAnalysis()
                if self.library.load(owner, key)[1] != revision:
                    raise LibraryError(409, "This series changed in another tab. Reopen it to see the latest draft.")
                result = self.full_state(state)
                return {name: result[name] for name in ("analysis", "playerPools", "report")}
        finally:
            with self._analysis_guard:
                slot["users"] -= 1
                if not slot["users"]:
                    del self._analysis_slots[slot_key]

    def model_answer(self, browser, text, state, analysis):
        catalog = self.catalog
        shortlist = [{"champion": catalog.name(row["id"]),
                      "reasons": [note for note in row["reasons"] if "sampled games" not in note]}
                     for row in analysis["recommendations"]]
        draft = view(state, catalog)
        context = {"ourMapSide": state["config"]["side"], "firstDraftSide": state["config"]["first"],
                   "game": len(state["games"]) + 1, "fearless": state["config"]["fearless"],
                   "nextEvent": draft["next"], "nextAlliedEvent": analysis["nextUs"],
                   "moves": [{**{k: v for k, v in row.items() if k != "id"}, "champion": catalog.name(row["id"])}
                             for row in state["actions"]],
                   "unavailableChampions": [catalog.name(cid) for cid in draft["blocked"]],
                   "legalShortlist": shortlist, "openRoles": analysis["openRoles"], "gaps": analysis["gaps"],
                   "historicalStatistics": "Computed separately on device and not supplied to the model."}
        prompt = json.dumps({"question": text, "draft": context}, ensure_ascii=False)
        return self.accounts.answer(browser, self.knowledge, prompt)


class Handler(BaseHTTPRequestHandler):
    def log_request(self, code="-", size="-"):
        # Keep request logs quiet; errors are still printed.
        pass

    def cookie_attributes(self):
        app = self.server.app
        if app.frame_ancestors and app.secure:
            # Embedded pages (such as a Hugging Face Space frame) need partitioned third-party cookies.
            return "HttpOnly; Secure; SameSite=None; Partitioned; Path=/"
        return "HttpOnly; SameSite=Lax; Path=/" + ("; Secure" if app.secure else "")

    def request_host(self):
        app = self.server.app
        if app.trust_proxy and self.headers.get("X-Forwarded-Host"):
            return self.headers["X-Forwarded-Host"].split(",")[0].strip()
        return self.headers.get("Host")

    def _cookie(self, name):
        cookies = SimpleCookie()
        try:
            cookies.load(self.headers.get("Cookie", ""))
        except (ValueError, TypeError):
            pass
        value = cookies[name].value if name in cookies else ""
        return value if re.fullmatch(r"[A-Za-z0-9_-]{43}", value) else ""

    def respond(self, status_code, payload, mime, browser="", target="", account=None):
        self.send_response(status_code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        app = self.server.app
        ancestors = app.frame_ancestors or "'none'"
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; img-src 'self' https://ddragon.leagueoflegends.com "
                         "https://static.lolesports.com/teams/ https://pem.lol/api/assets/teams/; "
                         "style-src 'self' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; "
                         f"frame-ancestors {ancestors}; base-uri 'none'; form-action 'self'")
        if app.secure:
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        attributes = self.cookie_attributes()
        if browser:
            self.send_header("Set-Cookie", f"{COOKIE}={browser}; {attributes}")
        if account is not None:
            age = SESSION_SECONDS if account else 0
            self.send_header("Set-Cookie", f"{LIBRARY_COOKIE}={account}; {attributes}; Max-Age={age}")
        if target:
            self.send_header("Location", target)
        try:
            self.end_headers()
            self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            # A newer draft can cancel a background analysis request.
            return

    def json(self, code, payload, browser="", account=None):
        self.respond(code, json.dumps(payload, ensure_ascii=False).encode(), "application/json; charset=utf-8",
                     browser, account=account)

    def owner(self, token):
        owner = self.server.app.library.user(token)
        if owner is None:
            raise LibraryError(401, "Sign in to access your series.")
        return owner

    def handle_request(self):
        app = self.server.app
        if self.request_host() not in app.hosts:
            self.json(403, {"error": "Open the app from its configured address."})
            return
        target = urlsplit(self.path)
        browser = self._cookie(COOKIE)
        account = self._cookie(LIBRARY_COOKIE)
        try:
            if self.command == "GET":
                if target.path in ASSETS:
                    name, mime = ASSETS[target.path]
                    content_type = mime + "; charset=utf-8" if mime.startswith("text/") else mime
                    self.respond(200, (STATIC / name).read_bytes(), content_type)
                elif target.path == "/series" or re.fullmatch(r"/series/[A-Za-z0-9_-]{22}", target.path):
                    self.respond(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
                elif target.path == "/favicon.ico":
                    self.respond(204, b"", "image/x-icon")
                elif target.path == "/api/bootstrap":
                    browser = browser or token_urlsafe(32)
                    self.json(200, app.bootstrap(browser, setup_only=target.query == "setup=1"), browser)
                elif target.path == "/api/account":
                    self.json(200, {"user": app.library.user(account)})
                elif target.path == "/api/series":
                    self.json(200, {"series": app.library.list(self.owner(account))})
                else:
                    self.json(404, {"error": "Page not found."})
                return
            if self.headers.get("Origin") != app.origin:
                self.json(403, {"error": "Open the app from its configured address."})
                return
            if self.headers.get_content_type() != "application/json":
                self.json(415, {"error": "Expected a JSON request."})
                return
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 96_000:
                self.json(413, {"error": "Request size is invalid."})
                return
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("Expected a JSON object.")
            if target.path == "/api/draft":
                self.json(200, app.draft(data, browser))
            elif target.path == "/api/account/login":
                # No attempt limit: a demo favours never locking anyone out. Password checks are slow scrypt,
                # and the library runs only a few at once.
                user, session = app.library.authenticate(data.get("username"), data.get("password"))
                app.library.sign_out(account)
                self.json(200, {"user": user}, account=session)
            elif target.path == "/api/account/logout":
                app.library.sign_out(account)
                self.json(200, {"user": None}, account="")
            elif target.path == "/api/series/delete":
                key = data.get("id")
                if not isinstance(key, str):
                    raise ValueError("Choose a series to delete.")
                app.library.delete(self.owner(account), key)
                self.json(200, {"deleted": key})
            elif target.path in ("/api/series/create", "/api/series/open", "/api/series/action", "/api/series/analysis",
                                 "/api/series/opinion", "/api/series/report"):
                self.json(200, app.saved_series(target.path, data, self.owner(account), browser))
            elif target.path == "/auth/api-key":
                self.owner(account)
                browser = browser or token_urlsafe(32)
                app.accounts.set_api_key(browser, data.get("key"), data.get("model", ""))
                self.json(200, {"auth": app.accounts.status(browser)}, browser)
            elif target.path == "/auth/logout":
                app.accounts.sign_out(browser)
                self.json(200, {"auth": app.accounts.status(browser)})
            else:
                self.json(404, {"error": "Page not found."})
        except LibraryError as error:
            body = {"error": str(error)}
            if isinstance(error, SupersededAnalysis):
                body["superseded"] = True
            self.json(error.status, body)
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            message = str(error) if type(error) in (ValueError, AccountError) else "Invalid draft input."
            self.json(400, {"error": message})
        except (OSError, sqlite3.Error):
            self.json(503, {"error": "A local data source is unavailable. Try reopening the app."})
        except Exception:
            traceback.print_exc()
            self.json(500, {"error": "DASH hit an internal error. Try again."})

    def tracked_request(self):
        # Count requests in progress so a shutdown can let them finish before the final backup.
        server = self.server
        lock = getattr(server, "active_lock", None)
        if lock is None:
            self.handle_request()
            return
        with lock:
            server.active += 1
        try:
            self.handle_request()
        finally:
            with lock:
                server.active -= 1

    do_GET = tracked_request
    do_POST = tracked_request


def wait_for_requests(server, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with server.active_lock:
            if not server.active:
                return True
        time.sleep(0.05)
    return False


def env_flag(name):
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


class Server(ThreadingHTTPServer):
    # The default queue of 5 refuses connections when a browser loads every module at once. One refused
    # module leaves the page blank.
    request_queue_size = 128


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=os.environ.get("LEDAR_HOST", "127.0.0.1"),
                        help="Address to listen on. Use 0.0.0.0 inside a container.")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8765")))
    parser.add_argument("--public-origin", default=os.environ.get("LEDAR_PUBLIC_ORIGIN", ""),
                        help="Public URL the browser uses, such as https://ledar.example.com, when hosted.")
    parser.add_argument("--frame-ancestors", default=os.environ.get("LEDAR_FRAME_ANCESTORS", ""),
                        help="Space-separated origins allowed to embed the app, such as https://huggingface.co.")
    parser.add_argument("--trust-proxy", action="store_true", default=env_flag("LEDAR_TRUST_PROXY"),
                        help="Read the client address and host from X-Forwarded-* headers set by a reverse proxy.")
    parser.add_argument("--offline", action="store_true", help="Use cached champions and skip the Riot CDN metadata request.")
    parser.add_argument("--analysis-workers", type=int, choices=(1, 2), default=2,
                        help="Allow parallel scoring with 2 workers, or use 1 for serial scoring.")
    args = parser.parse_args()
    public = args.public_origin.rstrip("/")
    if public and (urlsplit(public).scheme not in ("http", "https") or not urlsplit(public).netloc
                   or urlsplit(public).path):
        parser.error("--public-origin must look like https://host.example.com")
    snapshots = from_environment(STATE)
    if snapshots:
        try:
            found = snapshots.restore()
        except SnapshotError as error:
            raise SystemExit(str(error)) from None
        print("Restored saved accounts and series." if found else "No saved database yet; starting fresh.", flush=True)

    def stop(signum, frame):
        # Container platforms send SIGTERM before stopping; leave serve_forever so the final upload runs.
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    pool = (ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn"))
            if args.analysis_workers == 2 else nullcontext())
    with pool as executor, Server((args.host, args.port), Handler) as server:
        server.active, server.active_lock = 0, Lock()
        origin = public or f"http://127.0.0.1:{server.server_port}"
        server.app = App(origin, args.offline, state=STATE, analysis_executor=executor,
                         frame_ancestors=args.frame_ancestors.strip(), trust_proxy=args.trust_proxy)
        if snapshots:
            server.app.library.on_change = snapshots.changed
        provision(server.app.library)
        print(f"DASH listening at {origin}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            if snapshots:
                # Cloud Run allows 10 seconds after SIGTERM: let requests in progress commit, then save once more.
                wait_for_requests(server, 8)
                if snapshots.flush():
                    print("Saved accounts and series before stopping.", flush=True)


if __name__ == "__main__":
    main()
