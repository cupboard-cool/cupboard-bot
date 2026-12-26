from difflib import get_close_matches
from random import getrandbits

import messages


def is_bot_mentioned(text: str) -> bool:
    words = text.split()
    return any(
        name in words or get_close_matches(name, words)
        for name in messages.BOT_NAMES
    )


def _has_close_match(text: str, triggers: tuple[str, ...]) -> bool:
    return bool(get_close_matches(text, triggers, n=1, cutoff=0.7))


def find_response_rule(text: str) -> messages.ResponseRule | None:
    for rule in messages.DIRECTED_RULES:
        triggers = rule['triggers']
        contains_trigger = any(trigger in text for trigger in triggers)
        if contains_trigger or _has_close_match(text, triggers):
            return rule

    for rule in messages.PASSIVE_RULES:
        if text in rule['triggers']:
            return rule

    return None


def attempt_action(action: str | None) -> bool:
    for exception in messages.ACTION_EXCEPTIONS:
        if action == exception['text']:
            return exception['answer']

    return bool(getrandbits(1))
