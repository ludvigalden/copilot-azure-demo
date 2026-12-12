"""The phrases both the Teams bot and the stand-in model route on.

The bot routes a Teams message by keyword; the stand-in model plays the
real model's part with the same keywords. Keeping one list means a
phrase that opens a ticket in Teams opens one in the web chat too.
"""

from __future__ import annotations

GREETINGS = frozenset(
    {
        "hi",
        "hello",
        "hey",
        "hej",
        "good morning",
        "good afternoon",
        "thanks",
        "thank you",
    }
)
TICKET_TRIGGERS = (
    "escalate",
    "open a ticket",
    "create a ticket",
    "new ticket",
    "raise a ticket",
    "file a ticket",
    "log a ticket",
    "report a problem",
    "it support",
)
PROFILE_TRIGGERS = (
    "my profile",
    "who am i",
    "my manager",
    "my department",
    "my details",
)


def without_ticket_trigger(text: str) -> str | None:
    """The text with its first ticket trigger cut out, or None without one."""
    lowered = text.lower()
    trigger = next((t for t in TICKET_TRIGGERS if t in lowered), None)
    if trigger is None:
        return None
    index = lowered.index(trigger)
    after = text[index + len(trigger) :].lstrip(":- ")
    return f"{text[:index]}{after}"
