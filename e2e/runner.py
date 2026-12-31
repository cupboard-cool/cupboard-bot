"""Run local Telegram checks. No network access unless --live is supplied."""

import argparse
import time
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

from .clock import run_case
from .scenarios import scenarios
from .settings import PRIVATE, check, cli, client, configure, number, settings
from .telegram import Transport


def live_transport(values, stack, moderate):
    import main
    from scheduler_state import scheduler_lock

    PRIVATE.mkdir(mode=0o700, exist_ok=True)
    stack.enter_context(scheduler_lock(str(PRIVATE / "live")))
    bot = main.bot
    stack.callback(bot.stop_bot)
    observer = client(values)
    stack.callback(observer.disconnect)
    observer.connect()
    check(observer.is_user_authorized(), "Run python -m e2e.setup first.")
    me = observer.get_me()
    check(
        not me.bot and me.id == number(values, "OBSERVER_ID"),
        "Observer identity mismatch.",
    )
    bot_id = number(values, "BOT_ID")
    check(bot.get_me().id == bot_id, "Test bot identity mismatch.")
    groups = [number(values, k, group=True) for k in ("MAIN_CHAT_ID", "GIFT_CHAT_ID")]
    user = number(values, "TEST_USER_ID")
    dialogs = {dialog.id for dialog in observer.iter_dialogs()}
    for group in groups:
        chat = bot.get_chat(group)
        check(
            group in dialogs
            and chat.id == group
            and chat.type == "supergroup"
            and not chat.username,
            f"Expected a private test supergroup accessible to observer: {group}.",
        )
        role = bot.get_chat_member(group, bot_id)
        check(
            role.status == "administrator",
            "Make the test bot an admin of both test groups.",
        )
        if group == groups[1]:
            check(
                role.can_restrict_members, "Grant Restrict Members in the gift group."
            )
            if moderate:
                admin = bot.get_chat_member(group, me.id)
                check(
                    admin.status == "creator"
                    or getattr(admin, "can_invite_users", False),
                    "Observer needs invite rights for cleanup.",
                )
        member = bot.get_chat_member(group, user)
        check(
            member.status == "member" and not member.user.is_bot,
            "Test user must be a regular member of both groups.",
        )
    if moderate:
        # Cache the peer before the user is removed, also for StringSession.
        check(
            any(p.id == user for p in observer.iter_participants(groups[1], limit=100)),
            "Observer cannot locate the test user for re-invitation.",
        )
    profile = bot.get_chat(user)
    check(
        profile.id == user and profile.type == "private",
        "Check the test user ID and start the bot from that account.",
    )
    who = "@" + profile.username if profile.username else profile.first_name
    secondary = bot.get_chat(me.id)
    other = "@" + secondary.username if secondary.username else secondary.first_name
    return Transport(bot, observer, *groups, user, who, me.id, other)


def conversation(transport):
    """Poll a dedicated bot and route only the observer's private probes."""
    import messages

    bot, observer = transport.bot, transport.observer
    check(not bot.get_webhook_info().url, "Remove the test bot webhook before polling.")
    peer = observer.get_entity(bot.user.username)
    check(peer.id == bot.user.id, "Wrong conversation peer.")
    observer_id = observer.get_me().id
    last = bot.get_updates(offset=-1, timeout=10, long_polling_timeout=0)
    offset = last[-1].update_id + 1 if last else None
    for command, answers in [
        ("/try", [messages.TRY_PROMPT]),
        ("/follow", [messages.SUCCESSFUL_FOLLOW_RESPONSE]),
        ("/follow", [messages.ERROR_FOLLOW_RESPONSE]),
        ("/unfollow", [messages.SUCCESSFUL_UNFOLLOW_RESPONSE]),
        ("апчхи", messages.SNEEZE["responses"]),
    ]:
        sent = observer.send_message(peer, command)
        cleanup = [sent.id]
        try:
            end = time.monotonic() + 25
            routed = False
            while not routed and time.monotonic() < end:
                for update in bot.get_updates(
                    offset=offset, timeout=10, long_polling_timeout=2
                ):
                    offset = update.update_id + 1
                    msg = update.message
                    if (
                        msg
                        and msg.chat.id == observer_id
                        and msg.chat.type == "private"
                        and msg.text == command
                        and not routed
                    ):
                        # Bot and user private message IDs belong to different histories.
                        bot.process_new_updates([update])
                        routed = True
            check(routed, f"No update for {command}.")
            while time.monotonic() < end:
                replies = [
                    m
                    for m in observer.get_messages(peer, min_id=sent.id, limit=10)
                    if m.sender_id == peer.id
                ]
                if replies:
                    cleanup.extend(m.id for m in replies)
                    check(
                        len(replies) == 1 and replies[0].message in answers,
                        f"Unexpected response to {command}.",
                    )
                    break
                time.sleep(1)
            else:
                check(False, f"No reply to {command}.")
        finally:
            observer.delete_messages(peer, cleanup)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live",
        action="store_true",
        help="Send real messages in the configured test groups",
    )
    parser.add_argument(
        "--scenario", choices=[s.name for s in scenarios("example")] + ["conversation"]
    )
    parser.add_argument(
        "--allow-membership",
        action="store_true",
        help="Allow a real ban, unban and re-invitation of the test user",
    )
    args = parser.parse_args()
    check(args.live or args.scenario != "conversation", "Conversation requires --live.")
    check(
        not args.live or args.scenario != "membership" or args.allow_membership,
        "Membership requires --allow-membership.",
    )
    with ExitStack() as stack:
        folder = Path(stack.enter_context(TemporaryDirectory()))
        if args.live:
            values = settings()
            configure(values, folder)
            transport = live_transport(values, stack, args.allow_membership)
        else:
            configure(
                dict(
                    E2E_BOT_ID="123",
                    E2E_BOT_TOKEN="123:test",
                    E2E_MAIN_CHAT_ID="-1001",
                    E2E_GIFT_CHAT_ID="-1002",
                    E2E_TEST_USER_ID="7",
                    E2E_OBSERVER_ID="8",
                ),
                folder,
            )
            transport = Transport(
                None, None, -1001, -1002, 7, "@example", 8, "@observer"
            )
        print(
            "LIVE Telegram" if args.live else "OFFLINE scheduler rehearsal", flush=True
        )
        passed = 0
        for case in scenarios(transport.who, transport.other):
            if args.scenario and args.scenario != case.name:
                continue
            if args.live and case.moderate and not args.allow_membership:
                print("SKIP membership (requires --allow-membership)")
                continue
            print("RUN", case.name, flush=True)
            try:
                run_case(case, transport, folder, not args.live)
            finally:
                transport.cleanup()
            print("PASS", case.name, len(transport.sent), "messages")
            passed += 1
        if args.live and args.scenario in (None, "conversation"):
            print("RUN conversation", flush=True)
            conversation(transport)
            print("PASS conversation")
            passed += 1
        print(f"{passed} scenarios passed.")


if __name__ == "__main__":
    cli(main)
