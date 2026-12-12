"""The Bot Framework agent at /api/bot/messages (docs/agent.md).

Hosted on the Microsoft 365 Agents SDK for Python. Routing is plain
pattern dispatch on the phrases in ``intents``: greeting, reset,
escalation, profile, and knowledge questions, which run the same graph knowledge path as the
web app and reply with numbered sources. Bot callers are guests: the
sender fields a channel asserts are client-controllable and are not
verified Entra claims, so a bot-created ticket records the guest person
until Teams single sign-on supplies a verified user token, and the
profile intent says so outside Development.

Inbound, production requires a Bot Framework or Entra token whose
audience is the bot's app id (the managed identity's client id);
Development accepts unsigned local posts. Outbound replies authenticate
as the user-assigned managed identity, so no secret exists in this path.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable

from microsoft_agents.activity import Activity, ActivityTypes, Attachment
from microsoft_agents.activity.config import load_configuration_from_env
from microsoft_agents.hosting.core import (
    AgentApplication,
    AgentAuthConfiguration,
    AuthTypes,
    Connections,
    MemoryStorage,
    TurnContext,
    TurnState,
)
from microsoft_agents.hosting.fastapi import CloudAdapter

from .contract import Ticket
from .identity import GUEST, Caller
from .intents import (
    GREETINGS,
    PROFILE_TRIGGERS,
    TICKET_TRIGGERS,
    without_ticket_trigger,
)

logger = logging.getLogger(__name__)

GREETING = (
    "Hi! I'm the IT support assistant. Ask me a how-to question, "
    'say "escalate" to open a ticket, or ask for "my profile".'
)
HELLO = 'Hi! Ask me an IT how-to question, say "escalate" to open a ticket, or ask for "my profile".'
RESET = (
    'Okay, let\'s start over. Ask me an IT question or say "escalate" to open a ticket.'
)
FALLBACK = (
    "I can answer IT how-to questions from the knowledge base, "
    'open a support ticket (start your message with "escalate"), '
    "or show your profile. How can I help?"
)
NEED_SUMMARY = (
    "Tell me what the problem is and I'll open a ticket — for example: "
    '"escalate: my laptop won\'t boot".'
)
NO_SSO = (
    "Profile lookup over Teams needs single sign-on, which isn't wired up yet — "
    "until then your profile is available on the web app."
)


def route(text: str | None) -> str:
    """knowledge, ticket, profile, greeting, reset or fallback."""
    if not text or not text.strip():
        return "fallback"
    trimmed = text.strip().rstrip("?!.")
    lowered = trimmed.lower()
    if lowered in ("reset", "/reset", "start over"):
        return "reset"
    if lowered in GREETINGS:
        return "greeting"
    if any(trigger in lowered for trigger in TICKET_TRIGGERS):
        return "ticket"
    if any(trigger in lowered for trigger in PROFILE_TRIGGERS):
        return "profile"
    if trimmed.startswith("/"):
        return "fallback"
    return "knowledge"


def ticket_summary(text: str | None) -> str:
    """The message with the ticket trigger phrase removed."""
    raw = text or ""
    rest = without_ticket_trigger(raw)
    return (raw if rest is None else rest).strip()


def caller_from_activity(_activity: Activity) -> Caller:
    """Always the guest: channel-asserted identity is not a verified claim."""
    return Caller(kind="guest", person=GUEST)


def ticket_card(ticket: Ticket) -> dict:
    facts = [
        {"title": "Ticket", "value": ticket.number},
        {"title": "Caller", "value": ticket.caller.display_name},
    ]
    if ticket.url:
        facts.append({"title": "Link", "value": ticket.url})
    return {
        "type": "AdaptiveCard",
        "version": "1.4",
        "body": [
            {
                "type": "TextBlock",
                "size": "Medium",
                "weight": "Bolder",
                "text": "IT ticket created",
            },
            {"type": "TextBlock", "text": ticket.short_description, "wrap": True},
            {"type": "FactSet", "facts": facts},
        ],
    }


def create_agent(
    *,
    answer,
    tickets,
    directory,
    profile_available: bool,
    connection_manager=None,
    adapter=None,
):
    """The agent application; ``answer`` is the graph's knowledge path."""
    app = AgentApplication[TurnState](
        storage=MemoryStorage(),
        adapter=adapter,
        connection_manager=connection_manager,
        start_typing_timer=False,
        remove_recipient_mention=False,
    )

    @app.conversation_update("membersAdded")
    async def greet(context: TurnContext, _state: TurnState):
        recipient = (
            context.activity.recipient.id if context.activity.recipient else None
        )
        added = context.activity.members_added or []
        if any(member.id != recipient for member in added):
            await context.send_activity(GREETING)

    @app.activity(ActivityTypes.message)
    async def on_message(context: TurnContext, _state: TurnState):
        text = context.activity.text
        intent = route(text)
        if intent == "reset":
            await context.send_activity(RESET)
        elif intent == "greeting":
            await context.send_activity(HELLO)
        elif intent == "ticket":
            summary = ticket_summary(text)
            if not summary:
                await context.send_activity(NEED_SUMMARY)
                return
            caller = caller_from_activity(context.activity)
            ticket = await tickets.create(caller, summary, text, "normal")
            logger.info(
                "bot created ticket %s from activity %s",
                ticket.number,
                context.activity.id,
            )
            await context.send_activity(
                Activity(
                    type=ActivityTypes.message,
                    attachments=[
                        Attachment(
                            content_type="application/vnd.microsoft.card.adaptive",
                            content=ticket_card(ticket),
                        )
                    ],
                    input_hint="acceptingInput",
                )
            )
        elif intent == "profile":
            if not profile_available:
                await context.send_activity(NO_SSO)
                return
            profile = await directory.profile(Caller(kind="development", person=GUEST))
            lines = [f"{profile.display_name} <{profile.email}>"]
            if profile.department:
                lines.append(f"Department: {profile.department}")
            if profile.manager:
                lines.append(f"Manager: {profile.manager.display_name}")
            await context.send_activity("\n".join(lines))
        elif intent == "knowledge":
            result = await answer(text or "")
            reply = re.sub(r"\s+", " ", result.text).strip()
            if result.citations:
                listing = "\n".join(
                    f"[{n}] {cite.title}"
                    + (f" ({cite.url})" if cite.url.startswith("http") else "")
                    for n, cite in enumerate(result.citations, start=1)
                )
                reply = f"{reply}\n\nSources:\n{listing}"
            await context.send_activity(reply)
        else:
            await context.send_activity(FALLBACK)

    @app.error
    async def on_error(context: TurnContext, error: Exception):
        logger.exception("bot turn failed", exc_info=error)
        await context.send_activity(
            "Sorry, something went wrong. Try again in a moment."
        )

    return app


def auth_configuration(
    bot_app_id: str, tenant_id: str, development: bool
) -> AgentAuthConfiguration:
    """Inbound validation: the bot's app id as audience; anonymous in Development only."""
    if development and not bot_app_id:
        return AgentAuthConfiguration(anonymous_allowed=True)
    return AgentAuthConfiguration(
        auth_type=AuthTypes.user_managed_identity,
        client_id=bot_app_id,
        tenant_id=tenant_id or None,
        anonymous_allowed=development,
    )


class AnonymousConnections(Connections):
    """Development only: replies to the local caller without a token."""

    def __init__(self) -> None:
        from microsoft_agents.hosting.core.authorization.anonymous_token_provider import (
            AnonymousTokenProvider,
        )

        self.provider = AnonymousTokenProvider()

    def get_connection(self, connection_name):
        return self.provider

    def get_default_connection(self):
        return self.provider

    def get_token_provider(self, claims_identity, service_url):
        return self.provider

    def get_token_provider_from_activity(self, claims_identity, activity):
        return self.provider

    def get_default_connection_configuration(self):
        return self.provider.configuration


def connections(
    bot_app_id: str, tenant_id: str, development: bool = False
) -> Connections:
    """Outbound: the user-assigned managed identity, for every service URL."""
    if not bot_app_id:
        if not development:
            raise ValueError(
                "AZURE_CLIENT_ID is required for the bot outside Development."
            )
        return AnonymousConnections()
    from microsoft_agents.authentication.msal import MsalConnectionManager

    config = load_configuration_from_env(
        {
            "CONNECTIONS__SERVICE_CONNECTION__SETTINGS__AUTHTYPE": "UserManagedIdentity",
            "CONNECTIONS__SERVICE_CONNECTION__SETTINGS__CLIENTID": bot_app_id,
            "CONNECTIONS__SERVICE_CONNECTION__SETTINGS__TENANTID": tenant_id,
            "CONNECTIONS__SERVICE_CONNECTION__SETTINGS__SCOPES__0": "https://api.botframework.com/.default",
            "CONNECTIONSMAP__0__SERVICEURL": "*",
            "CONNECTIONSMAP__0__CONNECTION": "SERVICE_CONNECTION",
        }
    )
    return MsalConnectionManager(config=config)


def build_bot(settings, answer: Callable, tickets, directory, development: bool):
    manager = connections(settings.bot_app_id, settings.bot_tenant_id, development)
    adapter = CloudAdapter(connection_manager=manager)
    agent = create_agent(
        answer=answer,
        tickets=tickets,
        directory=directory,
        profile_available=development,
        connection_manager=manager,
        adapter=adapter,
    )
    auth = auth_configuration(settings.bot_app_id, settings.bot_tenant_id, development)
    return agent, adapter, auth
