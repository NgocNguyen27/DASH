"""Keep the accounts and series database in a Cloud Storage bucket across container restarts.

Hosted containers such as Cloud Run lose their disk when they stop. With LEDAR_BACKUP_BUCKET set, the server
downloads the last saved copy of series.sqlite3 before it starts, uploads a consistent copy after changes (at most
once per LEDAR_BACKUP_INTERVAL seconds, 30 by default) and uploads once more when it shuts down.

Each upload only replaces the copy this instance last read or wrote (a Cloud Storage generation match). During a
deploy, Cloud Run briefly runs the old and new instance together: a shutting-down instance never overwrites what a
live instance has saved since, and a live instance replaces a copy uploaded by one that has since been replaced.
"""

import json
import os
from pathlib import Path
import sqlite3
import tempfile
from threading import Lock, Timer
import time
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

METADATA_TOKEN = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"
STORAGE = "https://storage.googleapis.com"
MAX_RETRY_DELAY = 300.0


class SnapshotError(RuntimeError):
    pass


class GenerationConflict(RuntimeError):
    """The bucket copy changed since this instance last read or wrote it."""


class GcsClient:
    """Minimal Cloud Storage client using the runtime service account from the metadata server."""

    def __init__(self, bucket):
        self.bucket = bucket
        self._token = ("", 0.0)
        self._lock = Lock()

    def token(self):
        with self._lock:
            value, expires = self._token
            if value and expires > time.time() + 60:
                return value
            request = Request(METADATA_TOKEN, headers={"Metadata-Flavor": "Google"})
            with urlopen(request, timeout=5) as response:
                data = json.load(response)
            self._token = (data["access_token"], time.time() + int(data.get("expires_in", 300)))
            return self._token[0]

    def _object_url(self, name):
        return f"{STORAGE}/storage/v1/b/{quote(self.bucket, safe='')}/o/{quote(name, safe='')}"

    def get(self, name):
        """Return (bytes, generation), or (None, 0) when the object does not exist."""
        request = Request(self._object_url(name) + "?alt=media", headers={"Authorization": f"Bearer {self.token()}"})
        try:
            with urlopen(request, timeout=20) as response:
                return response.read(), int(response.headers.get("x-goog-generation") or 0)
        except HTTPError as error:
            if error.code == 404:
                return None, 0
            raise

    def generation(self, name):
        request = Request(self._object_url(name) + "?fields=generation",
                          headers={"Authorization": f"Bearer {self.token()}"})
        try:
            with urlopen(request, timeout=20) as response:
                return int(json.load(response)["generation"])
        except HTTPError as error:
            if error.code == 404:
                return 0
            raise

    def put(self, name, data, if_generation):
        """Upload only if the current generation matches (0 means the object must not exist yet)."""
        url = (f"{STORAGE}/upload/storage/v1/b/{quote(self.bucket, safe='')}/o"
               f"?uploadType=media&name={quote(name, safe='')}&ifGenerationMatch={int(if_generation)}")
        request = Request(url, data=data, method="POST", headers={
            "Authorization": f"Bearer {self.token()}", "Content-Type": "application/octet-stream"})
        try:
            with urlopen(request, timeout=20) as response:
                return int(json.load(response)["generation"])
        except HTTPError as error:
            if error.code == 412:
                raise GenerationConflict() from None
            raise


class Snapshots:
    def __init__(self, path, client, name="series.sqlite3", interval=30.0):
        self.path = Path(path)
        self.client = client
        self.name = name
        self.interval = interval
        self.dirty = False
        self.generation = 0
        # None until the first upload or restore; a freshly booted container's monotonic clock starts near 0.
        self.last_upload = None
        self.failures = 0
        self.timer = None
        self.state_lock = Lock()
        self.upload_lock = Lock()

    def restore(self):
        """Download the saved database before the app opens it. Returns True when a copy existed."""
        try:
            data, generation = self.client.get(self.name)
        except Exception as error:
            # Starting empty would later overwrite the good copy, so refuse to start instead.
            raise SnapshotError(f"Could not download the saved database ({type(error).__name__}).") from error
        self.generation = generation
        if data is None:
            return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".restore")
        temporary.write_bytes(data)
        temporary.replace(self.path)
        self.last_upload = time.monotonic()
        return True

    def changed(self):
        """Call after a write. Uploads now when the interval has passed, otherwise schedules an upload."""
        with self.state_lock:
            self.dirty = True
            wait = 0 if self.last_upload is None else self.interval - (time.monotonic() - self.last_upload)
            if wait > 0:
                self._arm(wait)
                return
        # Upload during the request: hosted containers may get little CPU between requests.
        self.upload()

    def _arm(self, delay):
        # Caller holds state_lock.
        if self.timer is None:
            self.timer = Timer(delay, self._scheduled)
            self.timer.daemon = True
            self.timer.start()

    def _scheduled(self):
        with self.state_lock:
            self.timer = None
        self.upload()

    def flush(self):
        """Upload pending changes when the container is shutting down."""
        with self.state_lock:
            if self.timer is not None:
                self.timer.cancel()
                self.timer = None
        return self.upload(final=True)

    def upload(self, final=False):
        with self.upload_lock:
            with self.state_lock:
                if not self.dirty:
                    return False
                self.dirty = False
            try:
                data = self._consistent_copy()
                try:
                    self.generation = self.client.put(self.name, data, self.generation)
                except GenerationConflict:
                    if final:
                        # A newer instance saved since we last did; ours is being replaced, so keep theirs.
                        print("Skipped the final save: a newer instance has already saved the database.", flush=True)
                        return False
                    # We are live and the copy came from an instance that has since been replaced.
                    self.generation = self.client.put(self.name, data, self.client.generation(self.name))
                    print("Replaced a database copy saved by an earlier instance.", flush=True)
            except (OSError, HTTPException, ValueError, KeyError, GenerationConflict, sqlite3.Error) as error:
                with self.state_lock:
                    self.dirty = True
                    self.failures += 1
                    delay = min(max(self.interval, 5.0) * 2 ** (self.failures - 1), MAX_RETRY_DELAY)
                    if not final:
                        self._arm(delay)
                print(f"Saving the database to Cloud Storage failed ({type(error).__name__}); "
                      + ("giving up while shutting down." if final else f"retrying in {delay:.0f}s."), flush=True)
                return False
            with self.state_lock:
                self.failures = 0
                self.last_upload = time.monotonic()
            return True

    def _consistent_copy(self):
        # SQLite's backup API copies a consistent database even while other threads write.
        handle, name = tempfile.mkstemp(suffix=".sqlite3")
        os.close(handle)
        try:
            source = sqlite3.connect(self.path)
            target = sqlite3.connect(name)
            try:
                source.backup(target)
            finally:
                target.close()
                source.close()
            return Path(name).read_bytes()
        finally:
            Path(name).unlink(missing_ok=True)


def from_environment(state):
    bucket = os.environ.get("LEDAR_BACKUP_BUCKET", "").strip()
    if not bucket:
        return None
    interval = float(os.environ.get("LEDAR_BACKUP_INTERVAL", "30") or 30)
    return Snapshots(Path(state) / "series.sqlite3", GcsClient(bucket), interval=interval)
