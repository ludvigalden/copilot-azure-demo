"""The Bot Framework door: routing rules and whole turns."""

from __future__ import annotations

import pytest
from conftest import BOT, ENTRA_ENV, client_for

from itsupport.app import Overrides, create_app
from itsupport.bot import route, ticket_summary
from itsupport.identity import StubDirectory
from itsupport.settings import load


@pytest.mark.parametrize(
    ("text", "intent"),
    [
        (None, "fallback"),
        ("", "fallback"),
        ("   ", "fallback"),
        ("reset", "reset"),
        ("/reset", "reset"),
        ("start over", "reset"),
        ("  RESET?  ", "reset"),
        ("hi", "greeting"),
        ("Hello", "greeting"),
        ("hej", "greeting"),
        ("good morning", "greeting"),
        ("escalate: my laptop won't boot", "ticket"),
        ("please escalate this", "ticket"),
        ("I need to open a ticket for the printer", "ticket"),
        ("report a problem with my monitor", "ticket"),
        ("show my profile", "profile"),
        ("who am i?", "profile"),
        ("my details please", "profile"),
        ("who is my manager", "profile"),
        ("How do I connect to the VPN?", "knowledge"),
        ("The VPN client keeps failing silently", "knowledge"),
        ("/clear-screen", "fallback"),
        ("escalate my profile", "ticket"),
    ],
)
def test_route_maps_text_to_intent(text, intent):
    assert route(text) == intent


@pytest.mark.parametrize(
    ("text", "summary"),
    [
        ("escalate: my laptop won't boot", "my laptop won't boot"),
        ("please escalate this", "please this"),
        ("escalate", ""),
        ("escalate:", ""),
        ("report a problem with my monitor", "with my monitor"),
        ("How do I connect to the VPN?", "How do I connect to the VPN?"),
        (None, ""),
    ],
)
def test_ticket_summary_strips_the_trigger(text, summary):
    assert ticket_summary(text) == summary


def activity(text: str | None = None, kind: str = "message", **extra) -> dict:
    return {
        "type": kind,
        "id": "activity-1",
        "channelId": "emulator",
        "serviceUrl": "http://localhost:1",
        "deliveryMode": "expectReplies",
        "from": {"id": "user-1", "name": "Someone"},
        "recipient": {"id": "bot", "name": "IT Support"},
        "conversation": {"id": "conversation-1"},
        **({"text": text} if text is not None else {}),
        **extra,
    }


async def turn(client, body) -> list[dict]:
    response = await client.post("/api/bot/messages", json=body)
    assert response.status_code == 200, response.text
    return response.json()["activities"]


async def test_knowledge_turn_answers_with_sources(dev_client):
    replies = await turn(dev_client, activity("How do I connect to the VPN?"))
    text = replies[-1]["text"]
    assert "Sources:" in text
    assert "[1] Connect to the VPN" in text


async def test_ticket_turn_creates_a_guest_ticket_and_a_card(dev_client, store):
    replies = await turn(dev_client, activity("escalate: my laptop won't boot"))
    card = replies[-1]["attachments"][0]
    assert card["contentType"] == "application/vnd.microsoft.card.adaptive"
    facts = {f["title"]: f["value"] for f in card["content"]["body"][2]["facts"]}
    assert facts["Caller"] == "Guest"
    owner, ticket = store.rows[0]
    assert owner is None  # a bot guest has no session, so no list shows it
    assert ticket.short_description == "my laptop won't boot"


async def test_ticket_without_summary_asks_for_one(dev_client, store):
    replies = await turn(dev_client, activity("escalate"))
    assert "what the problem is" in replies[-1]["text"]
    assert store.rows == []


async def test_greeting_reset_and_fallback(dev_client):
    assert "Hi!" in (await turn(dev_client, activity("hello")))[-1]["text"]
    assert (await turn(dev_client, activity("reset")))[-1]["text"]
    assert (await turn(dev_client, activity("/clear-screen")))[-1]["text"]


async def test_members_added_is_greeted(dev_client):
    replies = await turn(
        dev_client,
        activity(
            kind="conversationUpdate",
            membersAdded=[{"id": "user-1"}],
        ),
    )
    assert replies and replies[0]["text"]


PRODUCTION_ENV = {
    **{k: v for k, v in ENTRA_ENV.items() if k != "APP_ENVIRONMENT"},
    "Tickets__ServiceUri": "https://t.table.core.windows.net",
    "OpenAI__Endpoint": "https://ai.example",
    "Search__Endpoint": "https://srch.example",
}


async def test_production_bot_endpoint_requires_the_channel_token(store, dev_client):
    from itsupport.knowledge import LocalSearcher
    from itsupport.llm import StandInChatModel
    from itsupport.settings import REPO_ROOT

    app = create_app(
        load(PRODUCTION_ENV),
        Overrides(
            tickets=store,
            directory=StubDirectory(),
            searcher=LocalSearcher.from_directory(REPO_ROOT / "kb"),
            model=StandInChatModel(),
        ),
    )
    async with client_for(app) as client:
        response = await client.post("/api/bot/messages", json=activity("hello"))
        assert response.status_code == 401
        forged = {"Authorization": "Bearer not-a-token"}
        response = await client.post(
            "/api/bot/messages", json=activity("hello"), headers=forged
        )
        assert response.status_code == 401
    assert store.rows == []


async def test_development_profile_reads_the_stub(dev_client):
    replies = await turn(dev_client, activity("show my profile"))
    assert "Dev User" in replies[-1]["text"] or "sign" in replies[-1]["text"].lower()


def test_bot_audience_defaults_to_the_bot_identity():
    assert load(ENTRA_ENV).bot_audiences == (BOT,)
