import json
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from draft_room.domain.state import default_state
from draft_room.web.accounts import provision
from draft_room.web.library import Library
from draft_room.web.snapshots import GenerationConflict, SnapshotError, Snapshots


class MemoryBucket:
    """Cloud Storage stand-in with generations and ifGenerationMatch."""

    def __init__(self):
        self.objects = {}
        self.generations = {}
        self.puts = 0
        self.fail_get = False
        self.fail_put = False

    def get(self, name):
        if self.fail_get:
            raise OSError("network down")
        return self.objects.get(name), self.generations.get(name, 0)

    def generation(self, name):
        return self.generations.get(name, 0)

    def put(self, name, data, if_generation):
        if self.fail_put:
            raise OSError("network down")
        if self.generations.get(name, 0) != if_generation:
            raise GenerationConflict()
        self.puts += 1
        self.objects[name] = data
        self.generations[name] = self.generations.get(name, 0) + 1
        return self.generations[name]


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.bucket = MemoryBucket()

    def container(self, name, interval=0.0):
        """One container start: restore, open the library and save on change."""
        snapshots = Snapshots(self.root / name / "series.sqlite3", self.bucket, interval=interval)
        snapshots.restore()
        library = Library(snapshots.path)
        library.on_change = snapshots.changed
        return snapshots, library

    def test_series_and_sign_ins_survive_a_new_container(self):
        snapshots, library = self.container("first")
        library.set_password("Coach", "practice-password")
        owner, token = library.authenticate("Coach", "practice-password")
        key = library.create(owner, default_state())
        snapshots.flush()
        self.assertIn("series.sqlite3", self.bucket.objects)

        _, restored = self.container("second")
        self.assertEqual(restored.user(token), "Coach")
        self.assertEqual([row["id"] for row in restored.list("Coach")], [key])

    def test_uploads_are_spaced_out_and_flushed_on_shutdown(self):
        snapshots, library = self.container("first", interval=60)
        library.set_password("Coach", "practice-password")
        self.assertEqual(self.bucket.puts, 1, "the first change uploads at once")
        owner, _ = library.authenticate("Coach", "practice-password")
        library.create(owner, default_state())
        self.assertEqual(self.bucket.puts, 1, "later changes wait for the interval")
        self.assertIsNotNone(snapshots.timer)
        self.assertTrue(snapshots.flush())
        self.assertEqual(self.bucket.puts, 2)
        self.assertFalse(snapshots.flush(), "nothing left to upload")

    def test_first_change_uploads_at_once_on_a_freshly_booted_machine(self):
        snapshots, library = self.container("first", interval=60)
        with patch("draft_room.web.snapshots.time.monotonic", return_value=3.0):
            library.set_password("Coach", "practice-password")
        self.assertEqual(self.bucket.puts, 1)
        self.assertIsNone(snapshots.timer)

    def restored_ids(self, name):
        snapshots, library = self.container(name)
        return sorted(row["id"] for row in library.list("Coach"))

    def test_old_instance_shutting_down_never_overwrites_a_newer_save(self):
        old, old_library = self.container("old", interval=60)
        old_library.set_password("Coach", "practice-password")
        owner, _ = old_library.authenticate("Coach", "practice-password")
        old_library.create(owner, default_state())          # pending on the old instance
        new, new_library = self.container("new", interval=0)  # deploy: new instance restores
        created = new_library.create(owner, default_state())  # saved at once by the live instance
        with redirect_stdout(StringIO()) as output:
            self.assertFalse(old.flush())                     # old instance gets SIGTERM
        self.assertIn("newer instance", output.getvalue())
        self.assertIn(created, self.restored_ids("check"))

    def test_live_instance_replaces_a_copy_from_a_replaced_instance(self):
        old, old_library = self.container("old", interval=60)
        old_library.set_password("Coach", "practice-password")
        owner, _ = old_library.authenticate("Coach", "practice-password")
        new, new_library = self.container("new", interval=0)
        old_library.create(owner, default_state())
        old.flush()                                           # old saves after the new one restored
        with redirect_stdout(StringIO()) as output:
            created = new_library.create(owner, default_state())
        self.assertIn("earlier instance", output.getvalue())
        self.assertIn(created, self.restored_ids("check"))
        self.assertFalse(new.dirty)

    def test_reads_do_not_upload(self):
        snapshots, library = self.container("first")
        library.set_password("Coach", "practice-password")
        before = self.bucket.puts
        library.usernames()
        library.list("Coach")
        library.user("missing-token")
        self.assertEqual(self.bucket.puts, before)

    def test_scheduled_upload_runs_after_the_interval(self):
        snapshots, library = self.container("first", interval=0.2)
        library.set_password("Coach", "practice-password")
        library.set_password("Analyst", "practice-password")
        deadline = time.monotonic() + 5
        while self.bucket.puts < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(self.bucket.puts, 2)

    def test_failed_upload_is_retried(self):
        snapshots, library = self.container("first")
        self.bucket.fail_put = True
        with redirect_stdout(StringIO()) as output:
            library.set_password("Coach", "practice-password")
        self.assertIn("retrying in", output.getvalue())
        self.assertIsNotNone(snapshots.timer, "a failed upload schedules its own retry")
        self.assertNotIn("series.sqlite3", self.bucket.objects)
        self.bucket.fail_put = False
        self.assertTrue(snapshots.flush())
        _, restored = self.container("second")
        self.assertEqual(restored.usernames(), ["Coach"])

    def test_download_failure_stops_startup_instead_of_starting_empty(self):
        self.bucket.fail_get = True
        snapshots = Snapshots(self.root / "first" / "series.sqlite3", self.bucket)
        with self.assertRaises(SnapshotError):
            snapshots.restore()
        self.assertFalse(snapshots.path.exists())

    def test_missing_backup_starts_fresh(self):
        snapshots = Snapshots(self.root / "first" / "series.sqlite3", self.bucket)
        self.assertFalse(snapshots.restore())

    def test_uploaded_copy_is_a_valid_database(self):
        snapshots, library = self.container("first")
        library.set_password("Coach", "practice-password")
        copy = self.root / "copy.sqlite3"
        copy.write_bytes(self.bucket.objects["series.sqlite3"])
        with closing(sqlite3.connect(copy)) as conn:
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_unchanged_environment_accounts_keep_their_sign_ins(self):
        _, library = self.container("first")
        environ = {"LEDAR_ACCOUNTS": json.dumps({"coach": "coach-password"})}
        with redirect_stdout(StringIO()):
            provision(library, environ)
        _, token = library.authenticate("coach", "coach-password")
        with redirect_stdout(StringIO()):
            provision(library, environ)
        self.assertEqual(library.user(token), "coach")
        with redirect_stdout(StringIO()):
            provision(library, {"LEDAR_ACCOUNTS": json.dumps({"coach": "new-password"})})
        self.assertIsNone(library.user(token), "a changed password ends old sign-ins")


if __name__ == "__main__":
    unittest.main()
