"""Keep the accounts and series database in a Cloud Storage bucket across container restarts.

Hosted containers such as Cloud Run lose their disk when they stop. With LEDAR_BACKUP_BUCKET set, the server
downloads the last saved copy of series.sqlite3 before it starts, uploads a consistent copy after changes (at most
once per LEDAR_BACKUP_INTERVAL seconds, 30 by default) and uploads once more when it shuts down.

Run a single instance: two instances writing the same object would overwrite each other's changes.
"""

import json
import os
from pathlib import Path
import sqlite3
import tempfile
from threading import Lock, Timer
import time
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

METADATA_TOKEN = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"
STORAGE = "https://storage.googleapis.com"


class SnapshotError(RuntimeError):
    pass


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

    def get(self, name):
        url = f"{STORAGE}/storage/v1/b/{quote(self.bucket, safe='')}/o/{quote(name, safe='')}?alt=media"
        request = Request(url, headers={"Authorization": f"Bearer {self.token()}"})
        try:
            with urlopen(request, timeout=20) as response:
                return response.read()
        except HTTPError as error:
            if error.code == 404:
                return None
            raise

    def put(self, name, data):
        url = (f"{STORAGE}/upload/storage/v1/b/{quote(self.bucket, safe='')}/o"
               f"?uploadType=media&name={quote(name, safe='')}")
        request = Request(url, data=data, method="POST", headers={
            "Authorization": f"Bearer {self.token()}", "Content-Type": "application/octet-stream"})
        with urlopen(request, timeout=20) as response:
            response.read()


class Snapshots:
    def __init__(self, path, client, name="series.sqlite3", interval=30.0):
        self.path = Path(path)
        self.client = client
        self.name = name
        self.interval = interval
        self.dirty = False
        # None until the first upload or restore; a freshly booted container's monotonic clock starts near 0.
        self.last_upload = None
        self.timer = None
        self.state_lock = Lock()
        self.upload_lock = Lock()

    def restore(self):
        """Download the saved database before the app opens it. Returns True when a copy existed."""
        try:
            data = self.client.get(self.name)
        except Exception as error:
            # Starting empty would later overwrite the good copy, so refuse to start instead.
            raise SnapshotError(f"Could not download the saved database ({type(error).__name__}).") from error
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
                if self.timer is None:
                    self.timer = Timer(wait, self._scheduled)
                    self.timer.daemon = True
                    self.timer.start()
                return
        # Upload during the request: hosted containers may get little CPU between requests.
        self.upload()

    def _scheduled(self):
        with self.state_lock:
            self.timer = None
        self.upload()

    def flush(self):
        """Upload pending changes, for example when the container is shutting down."""
        with self.state_lock:
            if self.timer is not None:
                self.timer.cancel()
                self.timer = None
        return self.upload()

    def upload(self):
        with self.upload_lock:
            with self.state_lock:
                if not self.dirty:
                    return False
                self.dirty = False
            try:
                self.client.put(self.name, self._consistent_copy())
            except Exception as error:
                with self.state_lock:
                    self.dirty = True
                print(f"Saving the database to Cloud Storage failed ({type(error).__name__}); will retry.", flush=True)
                return False
            with self.state_lock:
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
