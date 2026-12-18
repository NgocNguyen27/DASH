"""Create LeDAR sign-in accounts. There is no public sign-up.

At startup the server reads accounts from the environment:

- LEDAR_ACCOUNTS: a JSON object of username to password, such as {"coach": "...", "judge-demo": "..."}.
- LEDAR_DEMO_USER and LEDAR_DEMO_PASSWORD: one more account, kept for single-account setups.

Each listed account is created, or its password reset when it differs, every time the server starts.
With LEDAR_ACCOUNTS_ONLY=1, accounts that are not listed can no longer sign in (their series are kept), so removing
someone from LEDAR_ACCOUNTS revokes them at the next start.
From a shell on the server, or `docker exec -it <container>`, you can also run:

    python -m draft_room.web.accounts set-password coach
    python -m draft_room.web.accounts list
"""

import argparse
from getpass import getpass
import json
import os

from draft_room.paths import STATE
from draft_room.web.library import Library, LibraryError


def configured_accounts(environ=None):
    environ = os.environ if environ is None else environ
    accounts = {}
    raw = environ.get("LEDAR_ACCOUNTS", "").strip()
    if raw:
        try:
            parsed = json.loads(raw)
        except ValueError:
            raise SystemExit('LEDAR_ACCOUNTS must be a JSON object, such as {"coach": "password"}.') from None
        if not isinstance(parsed, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in parsed.items()):
            raise SystemExit('LEDAR_ACCOUNTS must map each username to a password string.')
        accounts.update(parsed)
    name = environ.get("LEDAR_DEMO_USER", "").strip()
    password = environ.get("LEDAR_DEMO_PASSWORD", "")
    if name and password:
        accounts[name] = password
    return accounts


def provision(library, environ=None):
    """Create or reset every configured account. Passwords are never printed."""
    accounts = configured_accounts(environ)
    for name, password in accounts.items():
        if library.has_password(name, password):
            # Unchanged: keep the account's sign-ins, which a saved database carries across restarts.
            continue
        try:
            library.set_password(name, password)
        except LibraryError as error:
            raise SystemExit(f"Account {name!r} in the environment is invalid: {error}") from None
    environ = os.environ if environ is None else environ
    if environ.get("LEDAR_ACCOUNTS_ONLY", "").strip().lower() in ("1", "true", "yes", "on") and accounts:
        listed = {name.strip().casefold() for name in accounts}
        removed = [name for name in library.usernames() if name.casefold() not in listed and library.disable(name)]
        if removed:
            print(f"Accounts disabled: {', '.join(removed)}.", flush=True)
    if accounts:
        print(f"Accounts ready: {', '.join(sorted(accounts))}.", flush=True)
    return sorted(accounts)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    setter = commands.add_parser("set-password", help="Create an account or reset its password.")
    setter.add_argument("username")
    commands.add_parser("list", help="List account usernames.")
    args = parser.parse_args()
    library = Library(STATE / "series.sqlite3")
    if args.command == "list":
        for name in library.usernames():
            print(name)
        return
    password = getpass("Password (8–128 characters): ")
    if getpass("Repeat password: ") != password:
        raise SystemExit("The passwords do not match.")
    try:
        library.set_password(args.username, password)
    except LibraryError as error:
        raise SystemExit(str(error)) from None
    print(f"Account {args.username.strip()} is ready. Existing sign-ins for it were ended.")


if __name__ == "__main__":
    main()
