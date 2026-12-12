"""Shared fixtures: the app on its stand-ins, and a local Entra signing key."""

from __future__ import annotations

import json
import time
from collections.abc import Callable

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from itsupport.app import Overrides, create_app
from itsupport.identity import StubDirectory
from itsupport.settings import load
from itsupport.tickets import MemoryTicketStore

TENANT = "11111111-1111-1111-1111-111111111111"
CLIENT = "22222222-2222-2222-2222-222222222222"
BOT = "33333333-3333-3333-3333-333333333333"
ISSUER = f"https://login.microsoftonline.com/{TENANT}/v2.0"

DEV_ENV = {"APP_ENVIRONMENT": "Development", "RateLimit__PermitLimit": "1000"}
ENTRA_ENV = {
    **DEV_ENV,
    "AzureAd__TenantId": TENANT,
    "AzureAd__ClientId": CLIENT,
    "AZURE_CLIENT_ID": BOT,
}


@pytest.fixture(scope="session")
def signing_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(scope="session")
def foreign_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def token(signing_key) -> Callable[..., str]:
    """A v2 access token; keyword arguments override or drop (None) claims."""

    def make(key=None, **overrides) -> str:
        now = int(time.time())
        claims = {
            "aud": CLIENT,
            "iss": ISSUER,
            "tid": TENANT,
            "iat": now,
            "nbf": now,
            "exp": now + 3600,
            "scp": "access_as_user",
            "name": "Ada Lovelace",
            "preferred_username": "Ada.Lovelace@example.com",
        }
        claims.update(overrides)
        claims = {k: v for k, v in claims.items() if v is not None}
        return jwt.encode(claims, key or signing_key, algorithm="RS256")

    return make


def client_for(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=("203.0.113.9", 4000)),
        base_url="http://testserver",
    )


@pytest.fixture
def store() -> MemoryTicketStore:
    return MemoryTicketStore()


@pytest.fixture
async def dev_client(store):
    app = create_app(load(DEV_ENV), Overrides(tickets=store))
    async with client_for(app) as client:
        yield client


@pytest.fixture
def entra_app(store, signing_key):
    def make(env: dict | None = None, **overrides):
        settings = load({**ENTRA_ENV, **(env or {})})
        # Graph is out of reach in tests; a test that needs the directory
        # passes its own.
        overrides.setdefault("directory", StubDirectory())
        seams = Overrides(
            tickets=store,
            key_resolver=lambda _token: signing_key.public_key(),
            **overrides,
        )
        return create_app(settings, seams)

    return make


@pytest.fixture
async def entra_client(entra_app):
    async with client_for(entra_app()) as client:
        yield client


def sse_events(body: str) -> list[dict]:
    """The JSON events of a text/event-stream body."""
    return [
        json.loads(line.removeprefix("data: "))
        for line in body.splitlines()
        if line.startswith("data: ")
    ]
