"""Bound the bot to the two test chats and verify deliveries from a user session."""

import time
from types import SimpleNamespace

from telethon.tl.functions.channels import InviteToChannelRequest

from .settings import Failure, check


class Transport:
    def __init__(self, bot, observer, main, gift, user, who, second, other):
        self.bot, self.observer = bot, observer
        self.main, self.gift, self.user = main, gift, user
        self.who = who
        self.second, self.other = second, other
        self.chats = (main, gift)
        self.receipts = {chat: [] for chat in self.chats}
        self.next_send = {}
        self.ban_attempted = False
        self.simulated_status = "member"

    def begin(self, moderate):
        self.moderate = moderate
        self.sent = []
        if self.observer:
            self.baseline = {}
            for chat in self.chats:
                latest = self.observer.get_messages(chat, limit=1)
                self.baseline[chat] = latest[0].id if latest else 0
                self.receipts[chat].clear()

    def get_chat(self, user):
        check(user in (self.user, self.second), "Unexpected mention lookup.")
        if self.bot:
            return self.bot.get_chat(user)
        name = self.who if user == self.user else self.other
        return SimpleNamespace(username=name[1:], first_name="Example")

    def get_chat_member(self, chat, user):
        check(
            int(chat) == self.gift and user == self.user,
            "Unexpected membership lookup.",
        )
        if self.bot:
            return self.bot.get_chat_member(chat, user)
        return SimpleNamespace(status=self.simulated_status)

    def status(self):
        return self.get_chat_member(self.gift, self.user).status

    def ban_chat_member(self, chat, user):
        check(
            self.moderate
            and int(chat) == self.gift
            and user == self.user
            and self.status() == "member",
            "Refusing unexpected ban.",
        )
        self.ban_attempted = True
        if self.bot:
            return self.bot.ban_chat_member(chat, user)
        self.simulated_status = "kicked"
        return True

    def unban_chat_member(self, chat, user, *, only_if_banned):
        check(
            self.ban_attempted
            and int(chat) == self.gift
            and user == self.user
            and only_if_banned,
            "Refusing unexpected unban.",
        )
        if self.bot:
            return self.bot.unban_chat_member(chat, user, only_if_banned=True)
        self.simulated_status = "left"
        return True

    def send_message(self, chat, text, **kwargs):
        chat = int(chat)
        check(chat in self.chats, "Unexpected destination.")
        if self.bot:
            time.sleep(max(0, self.next_send.get(chat, 0) - time.monotonic()))
            result = self.bot.send_message(chat, text, **kwargs)
            self.next_send[chat] = time.monotonic() + 3
            self.receipts[chat].append(result.message_id)
            check(result.chat.id == chat, "Unexpected Telegram destination.")
            text = result.text
        self.sent.append((self.clock(), chat, text))
        return True

    def verify(self):
        if not self.observer:
            return
        from telethon.tl.types import MessageEntityMention, MessageEntityMentionName

        for chat in self.chats:
            expected = [
                (msg_id, text)
                for msg_id, text in zip(
                    self.receipts[chat],
                    [text for _, dest, text in self.sent if dest == chat],
                    strict=True,
                )
            ]
            for attempt in range(6):
                history = self.observer.get_messages(
                    chat, min_id=self.baseline[chat], limit=100
                )
                check(len(history) < 100, "Test chat is too busy to verify history.")
                seen = [
                    m
                    for m in reversed(history)
                    if m.sender_id == self.bot.user.id and m.message
                ]
                if [(m.id, m.message) for m in seen] == expected:
                    break
                time.sleep(1)
            else:
                raise Failure(
                    f"Observer history mismatch in {chat}: expected {len(expected)}, saw {len(seen)}."
                )
            for message in seen:
                if message.message in ("🎂", "🎉"):
                    continue
                targets = [(self.user, self.who)]
                if message.message == f"С НОВЫМ ГОДОМ, {self.who}, {self.other}!":
                    targets.append((self.second, self.other))
                entities = message.get_entities_text()
                for uid, name in targets:
                    check(
                        any(
                            (
                                isinstance(e, MessageEntityMentionName)
                                and e.user_id == uid
                            )
                            or (isinstance(e, MessageEntityMention) and value == name)
                            for e, value in entities
                        ),
                        "Missing or incorrect Telegram mention.",
                    )

    def cleanup(self):
        if not self.bot:
            return
        try:
            if self.ban_attempted:
                if self.status() == "kicked":
                    self.bot.unban_chat_member(
                        self.gift, self.user, only_if_banned=True
                    )
                if self.status() == "left":
                    self.observer(InviteToChannelRequest(self.gift, [self.user]))
                check(
                    self.status() == "member",
                    "Rejoin the test user to the gift supergroup.",
                )
        finally:
            for chat, ids in self.receipts.items():
                if ids:
                    self.bot.delete_messages(chat, ids)
                    ids.clear()
