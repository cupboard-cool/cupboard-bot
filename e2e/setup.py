"""Authenticate a dedicated observer interactively. Do not print the session."""

import argparse
from getpass import getpass

from dotenv import set_key

from .settings import ENV, SESSION, check, cli, client, settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--string",
        action="store_true",
        help="Save a StringSession directly into .env.e2e",
    )
    args = parser.parse_args()
    values = settings()
    check(
        not values.get("E2E_OBSERVER_SESSION") or args.string,
        "Clear E2E_OBSERVER_SESSION before switching to file login.",
    )
    observer = client(values, setup=True, string=args.string)
    try:
        observer.start(
            phone=lambda: input("Observer phone (+country code): "),
            code_callback=lambda: getpass("Telegram code: "),
            password=lambda: getpass("Two-step password: "),
        )
        me = observer.get_me()
        check(me and not me.bot, "The observer must be a user account.")
        expected = values.get("E2E_OBSERVER_ID")
        check(not expected or expected == str(me.id), "Wrong observer account.")
        if args.string:
            set_key(str(ENV), "E2E_OBSERVER_SESSION", observer.session.save())
        else:
            SESSION.chmod(0o600)
        set_key(str(ENV), "E2E_OBSERVER_ID", str(me.id))
        ENV.chmod(0o600)
        print(f"Authenticated observer {me.id}. Session saved locally.")
    finally:
        observer.disconnect()


if __name__ == "__main__":
    cli(main)
