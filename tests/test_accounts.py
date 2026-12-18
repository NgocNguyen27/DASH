import json
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from draft_room.web.accounts import configured_accounts, provision
from draft_room.web.library import Library, LibraryError


class AccountProvisioningTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.library = Library(Path(directory.name) / "series.sqlite3")

    def provision(self, environ):
        output = StringIO()
        with redirect_stdout(output):
            names = provision(self.library, environ)
        return names, output.getvalue()

    def test_several_accounts_sign_in_separately(self):
        environ = {"LEDAR_ACCOUNTS": json.dumps({"coach": "coach-password", "judge-demo": "judge-password"}),
                   "LEDAR_DEMO_USER": "analyst", "LEDAR_DEMO_PASSWORD": "analyst-password"}
        names, output = self.provision(environ)
        self.assertEqual(names, ["analyst", "coach", "judge-demo"])
        self.assertEqual(self.library.usernames(), ["analyst", "coach", "judge-demo"])
        self.assertNotIn("password", output.replace("Accounts ready", ""))
        coach, _ = self.library.authenticate("coach", "coach-password")
        judge, _ = self.library.authenticate("judge-demo", "judge-password")
        with self.assertRaises(LibraryError):
            self.library.authenticate("judge-demo", "coach-password")
        self.assertEqual(self.library.list(coach), [])
        self.assertEqual(self.library.list(judge), [])

    def test_restart_resets_listed_passwords_and_keeps_others(self):
        self.library.set_password("guest", "guest-password")
        self.provision({"LEDAR_ACCOUNTS": json.dumps({"coach": "first-password"})})
        self.provision({"LEDAR_ACCOUNTS": json.dumps({"coach": "second-password"})})
        self.library.authenticate("coach", "second-password")
        with self.assertRaises(LibraryError):
            self.library.authenticate("coach", "first-password")
        self.library.authenticate("guest", "guest-password")

    def test_accounts_only_disables_unlisted_accounts(self):
        self.library.set_password("guest", "guest-password")
        _, token = self.library.authenticate("guest", "guest-password")
        environ = {"LEDAR_ACCOUNTS": json.dumps({"coach": "coach-password"}), "LEDAR_ACCOUNTS_ONLY": "1"}
        _, output = self.provision(environ)
        self.assertIn("Accounts disabled: guest", output)
        self.assertNotIn("guest-password", output)
        self.assertIsNone(self.library.user(token))
        with self.assertRaises(LibraryError):
            self.library.authenticate("guest", "guest-password")
        self.library.authenticate("coach", "coach-password")
        # Without the flag, unlisted accounts are left alone.
        self.library.set_password("guest", "guest-password")
        self.provision({"LEDAR_ACCOUNTS": json.dumps({"coach": "coach-password"})})
        self.library.authenticate("guest", "guest-password")

    def test_invalid_settings_stop_startup_without_echoing_passwords(self):
        for raw in ("not json", '["coach"]', '{"coach": 12345678}'):
            with self.assertRaises(SystemExit):
                configured_accounts({"LEDAR_ACCOUNTS": raw})
        with self.assertRaises(SystemExit) as caught:
            self.provision({"LEDAR_ACCOUNTS": json.dumps({"coach": "short"})})
        self.assertIn("coach", str(caught.exception))
        self.assertNotIn("short", str(caught.exception).replace("8–128", ""))
        self.assertEqual(configured_accounts({}), {})


if __name__ == "__main__":
    unittest.main()
