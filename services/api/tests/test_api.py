"""The HTTP surface: configuration, identity, rate limiting, tickets, chat."""

from __future__ import annotations

import pytest
from conftest import BOT, CLIENT, DEV_ENV, client_for, sse_events

from itsupport import contract as c
from itsupport.app import Overrides, create_app
from itsupport.identity import DirectoryUnavailable, Origin
from itsupport.settings import ConfigurationError, load
from itsupport.tickets import PATTERN


async def test_health(dev_client):
    response = await dev_client.get("/health")
    assert response.json() == {"status": "ok"}


async def test_config_without_entra_is_guest_only(dev_client):
    assert (await dev_client.get("/api/config")).json() == {"auth": None}


async def test_config_with_entra_names_the_api_scope(entra_client):
    auth = (await entra_client.get("/api/config")).json()["auth"]
    assert auth["clientId"] == CLIENT
    assert auth["scope"] == f"api://{CLIENT}/access_as_user"


async def test_development_caller_without_entra(dev_client):
    profile = (await dev_client.get("/api/me")).json()
    assert profile["displayName"] == "Dev User"
    assert profile["manager"]["displayName"]


async def test_bearer_without_entra_is_refused(dev_client):
    response = await dev_client.get("/api/me", headers={"Authorization": "Bearer x"})
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


async def test_guest_without_token_gets_the_guest_profile(entra_client):
    profile = (await entra_client.get("/api/me")).json()
    assert profile["displayName"] == "Guest"
    assert profile["email"] == "guest@example.com"


class FixedDirectory:
    origin: Origin = "directory"

    def __init__(self, error=None):
        self.error = error
        self.callers = []

    async def profile(self, caller):
        self.callers.append(caller)
        if self.error:
            raise self.error
        return c.UserProfile(display_name=caller.person.display_name, email="x@y")


async def test_valid_token_reaches_the_directory_as_the_user(entra_app, token):
    directory = FixedDirectory()
    async with client_for(entra_app(directory=directory)) as client:
        response = await client.get(
            "/api/me", headers={"Authorization": f"Bearer {token()}"}
        )
    assert response.status_code == 200
    assert directory.callers[0].kind == "user"
    assert directory.callers[0].token == token()  # forwarded for on-behalf-of


@pytest.mark.parametrize(
    "claims",
    [
        pytest.param({"aud": f"api://{CLIENT}"}, id="identifier-uri-audience"),
        pytest.param({"aud": BOT}, id="bot-audience"),
        pytest.param({"iss": "https://sts.windows.net/other/"}, id="issuer"),
        pytest.param({"exp": 1_000_000, "iat": 999_000}, id="expired"),
        pytest.param({"scp": "User.Read"}, id="wrong-scope"),
        pytest.param({"scp": None, "roles": ["Tickets.All"]}, id="app-only"),
        pytest.param({"preferred_username": None}, id="no-username"),
        pytest.param({"tid": "99999999-9999-9999-9999-999999999999"}, id="tenant"),
    ],
)
async def test_bad_tokens_are_refused(entra_client, token, claims):
    response = await entra_client.get(
        "/api/me", headers={"Authorization": f"Bearer {token(**claims)}"}
    )
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


async def test_token_signed_by_another_key_is_refused(entra_client, token, foreign_key):
    bad = token(key=foreign_key)
    response = await entra_client.get(
        "/api/me", headers={"Authorization": f"Bearer {bad}"}
    )
    assert response.status_code == 401


@pytest.mark.parametrize("header", ["Basic abc", "Bearer", "Bearer   "])
async def test_malformed_authorization_is_refused(entra_client, header):
    response = await entra_client.get("/api/me", headers={"Authorization": header})
    assert response.status_code == 401


@pytest.mark.parametrize(
    ("consent", "code"), [(True, "consent_required"), (False, "unavailable")]
)
async def test_profile_unavailable_is_503(entra_app, token, consent, code):
    directory = FixedDirectory(DirectoryUnavailable(consent))
    async with client_for(entra_app(directory=directory)) as client:
        response = await client.get(
            "/api/me", headers={"Authorization": f"Bearer {token()}"}
        )
    assert response.status_code == 503
    assert response.json() == {"code": code}


async def test_rate_limit_spends_permits_before_authentication(store):
    app = create_app(
        load({**DEV_ENV, "RateLimit__PermitLimit": "2"}), Overrides(tickets=store)
    )
    async with client_for(app) as client:
        bad = {"Authorization": "Bearer nope"}
        assert (await client.get("/api/me", headers=bad)).status_code == 401
        assert (await client.get("/api/me")).status_code == 200
        assert (await client.get("/api/me")).status_code == 429
        # The rightmost forwarded address is the client the ingress saw.
        other = {"X-Forwarded-For": "198.51.100.1, 192.0.2.44"}
        assert (await client.get("/api/me", headers=other)).status_code == 200
        # A client-supplied entry to the left does not buy a fresh window.
        spoof = {"X-Forwarded-For": "10.0.0.1, 192.0.2.44"}
        assert (await client.get("/api/me", headers=spoof)).status_code == 200
        assert (await client.get("/api/me", headers=spoof)).status_code == 429


@pytest.mark.parametrize(
    ("env", "message"),
    [
        ({}, "AzureAd__ClientId"),
        ({"AzureAd__ClientId": CLIENT}, "AzureAd__TenantId"),
        (
            {
                "AzureAd__ClientId": CLIENT,
                "AzureAd__TenantId": "t",
                "AZURE_CLIENT_ID": BOT,
            },
            "Tickets__ServiceUri",
        ),
        (
            {
                "AzureAd__ClientId": CLIENT,
                "AzureAd__TenantId": "t",
                "AZURE_CLIENT_ID": BOT,
                "Tickets__ServiceUri": "https://t.table.core.windows.net",
            },
            "OpenAI__Endpoint",
        ),
        (
            {"AzureAd__ClientId": CLIENT, "AzureAd__TenantId": "t"},
            "AZURE_CLIENT_ID",
        ),
    ],
)
def test_production_refuses_stand_ins(env, message):
    with pytest.raises(ConfigurationError, match=message):
        load(env)


def test_production_settings_read_the_terraform_names():
    settings = load(
        {
            "AzureAd__ClientId": CLIENT,
            "AzureAd__TenantId": "t",
            "AzureAd__ClientCredentials__0__SourceType": "SignedAssertionFromManagedIdentity",
            "AzureAd__ClientCredentials__0__ManagedIdentityClientId": "mi",
            "AZURE_CLIENT_ID": BOT,
            "Tickets__ServiceUri": "https://t.table.core.windows.net",
            "OpenAI__Endpoint": "https://ai.example",
            "OpenAI__DeploymentName": "chat-staging",
            "Search__Endpoint": "https://srch.example",
            "Search__IndexName": "kb-staging",
        }
    )
    assert not settings.development
    assert settings.entra is not None
    assert settings.entra.credential_source == "SignedAssertionFromManagedIdentity"
    assert settings.entra.managed_identity_client_id == "mi"
    assert settings.bot_audiences == (BOT,)
    assert settings.chat_deployment == "chat-staging"
    assert settings.semantic_configuration == "kb-staging-semantic"
    assert not settings.stand_in_model and not settings.stand_in_search


async def test_ticket_create_list_and_get_for_a_user(entra_client, token):
    auth = {"Authorization": f"Bearer {token()}"}
    created = await entra_client.post(
        "/api/tickets",
        json={"shortDescription": "Monitor flickers", "urgency": "low"},
        headers=auth,
    )
    assert created.status_code == 201
    ticket = created.json()
    assert ticket["caller"]["displayName"] == "Ada Lovelace"
    assert ticket["status"] == "new" and ticket["urgency"] == "low"
    import re

    assert re.fullmatch(PATTERN, ticket["number"])
    listing = (await entra_client.get("/api/tickets", headers=auth)).json()
    assert listing["scope"] == "caller"
    assert [t["number"] for t in listing["tickets"]] == [ticket["number"]]
    # The email's case does not split one person's tickets.
    other_case = {
        "Authorization": f"Bearer {token(preferred_username='ada.lovelace@EXAMPLE.com')}"
    }
    found = await entra_client.get(
        f"/api/tickets/{ticket['number']}", headers=other_case
    )
    assert found.status_code == 200


async def test_guest_tickets_are_scoped_to_the_guest_session(entra_client, token):
    mine = {"X-Guest-Session": "session-aaaa-1111"}
    theirs = {"X-Guest-Session": "session-bbbb-2222"}
    created = (
        await entra_client.post(
            "/api/tickets", json={"shortDescription": "Wi-Fi drops"}, headers=mine
        )
    ).json()
    assert created["caller"]["displayName"] == "Guest"
    number = created["number"]
    assert (
        len((await entra_client.get("/api/tickets", headers=mine)).json()["tickets"])
        == 1
    )
    listing = (await entra_client.get("/api/tickets", headers=theirs)).json()
    assert listing == {"tickets": [], "scope": "guest_session"}
    assert (
        await entra_client.get(f"/api/tickets/{number}", headers=theirs)
    ).status_code == 404
    assert (await entra_client.get("/api/tickets")).json()["tickets"] == []
    user = {"Authorization": f"Bearer {token()}"}
    assert (
        await entra_client.get(f"/api/tickets/{number}", headers=user)
    ).status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"shortDescription": ""},
        {"shortDescription": "x" * 161},
        {"shortDescription": "ok", "urgency": "critical"},
        {"shortDescription": "ok", "description": "x" * 4001},
    ],
)
async def test_invalid_ticket_requests_are_400(dev_client, body):
    assert (await dev_client.post("/api/tickets", json=body)).status_code == 400


async def test_answers_carry_citations_chunks_and_sources(dev_client):
    response = await dev_client.post(
        "/api/answers", json={"question": "How do I connect to the VPN?"}
    )
    assert response.status_code == 200
    answer = response.json()
    assert answer["text"]
    assert 1 <= len(answer["citations"]) <= 3
    assert 1 <= len(answer["chunks"]) <= 3
    assert "/kb/vpn.md#" in answer["citations"][0]["url"]
    assert [s["index"] for s in answer["sources"]] == list(
        range(1, len(answer["sources"]) + 1)
    )


async def test_chat_needs_a_message_or_a_resume(dev_client):
    assert (await dev_client.post("/api/chat", json={})).status_code == 400
    assert (
        await dev_client.post("/api/chat", json={"message": "  "})
    ).status_code == 400


async def test_chat_streams_contract_events(dev_client):
    response = await dev_client.post(
        "/api/chat", json={"message": "How do I connect to the VPN?"}
    )
    assert response.headers["content-type"].startswith("text/event-stream")
    events = sse_events(response.text)
    for event in events:
        c.ChatEvent.model_validate(event)
    assert events[0]["type"] == "RUN_STARTED"
    assert events[-1]["type"] == "RUN_FINISHED"


async def test_unknown_api_path_is_404_and_spa_serves_index(store, tmp_path):
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "index.html").write_text("<!doctype html><title>IT</title>")
    app = create_app(
        load({**DEV_ENV, "STATIC_DIR": str(tmp_path)}), Overrides(tickets=store)
    )
    async with client_for(app) as client:
        assert "IT" in (await client.get("/tickets/mine")).text
        assert (await client.get("/assets/app.js")).status_code == 200
        assert (await client.get("/api/nope")).status_code == 404
        assert (await client.get("/../pyproject.toml")).status_code in (200, 404)
