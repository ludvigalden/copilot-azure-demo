"""Who is calling, and their directory profile (ADR 0006).

Sign-in is optional. No ``Authorization`` header means a guest; a valid
Entra access token for this API with the delegated ``access_as_user``
scope means that user; any other presented credential is a 401 challenge,
never a silent downgrade to guest. In Development without Entra a fixed
development user stands in, and a presented credential is challenged the
same way.

The profile of a signed-in caller is read from Microsoft Graph on the
caller's behalf (on-behalf-of flow). Deployed, the API's client credential
is a signed assertion from the container app's managed identity, so no
client secret exists; locally a client secret may stand in.
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import Literal, Protocol

import httpx
import jwt

from .contract import Person, UserProfile
from .settings import EntraSettings

GUEST = Person(display_name="Guest", email="guest@example.com")
DEV = Person(display_name="Dev User", email="dev.user@example.com")
REQUIRED_SCOPE = "access_as_user"
_SESSION = re.compile(r"^[A-Za-z0-9\-_]{8,64}$")


@dataclass(frozen=True)
class Caller:
    kind: Literal["guest", "user", "development"]
    person: Person
    token: str | None = None
    guest_session: str | None = None

    @property
    def owner_key(self) -> str | None:
        """Whose tickets this caller may list; None when no list is theirs."""
        if self.kind == "guest":
            return f"guest:{self.guest_session}" if self.guest_session else None
        return self.person.email.lower()


def guest(session_header: str | None) -> Caller:
    session = (
        session_header if session_header and _SESSION.match(session_header) else None
    )
    return Caller(kind="guest", person=GUEST, guest_session=session)


class Unauthorized(Exception):
    """A presented credential failed authentication."""


class TokenValidator:
    """Validates Entra v2 access tokens for this API's client id."""

    def __init__(self, entra: EntraSettings, key_resolver=None):
        self.entra = entra
        if key_resolver is None:
            client = jwt.PyJWKClient(
                f"{entra.authority}/discovery/v2.0/keys", cache_keys=True
            )
            key_resolver = lambda token: client.get_signing_key_from_jwt(token).key
        self.key_resolver = key_resolver

    async def validate(self, token: str) -> dict:
        try:
            key = await asyncio.to_thread(self.key_resolver, token)
            claims = jwt.decode(
                token,
                key=key,
                algorithms=["RS256"],
                # v2 tokens name the client id as the audience; the
                # identifier URI and the bot's app id are both refused.
                audience=self.entra.client_id,
                issuer=self.entra.issuer,
                leeway=300,
                options={"require": ["exp", "iat", "aud", "iss"]},
            )
        except (jwt.PyJWTError, ValueError) as error:
            raise Unauthorized(type(error).__name__) from error
        if claims.get("tid") and claims["tid"] != self.entra.tenant_id:
            raise Unauthorized("tenant")
        scopes = str(claims.get("scp") or "").split()
        if REQUIRED_SCOPE not in scopes:
            # App-only (roles) tokens and unrelated delegated scopes alike.
            raise Unauthorized("scope")
        if not claims.get("preferred_username"):
            raise Unauthorized("username")
        return claims


async def resolve_caller(
    authorization: str | None,
    guest_session: str | None,
    validator: TokenValidator | None,
) -> Caller:
    """The caller of one request; raises Unauthorized on a bad credential."""
    if authorization is not None:
        scheme, _, token = authorization.strip().partition(" ")
        if validator is None or scheme.lower() != "bearer" or not token.strip():
            raise Unauthorized("credential")
        claims = await validator.validate(token.strip())
        email = str(claims["preferred_username"])
        return Caller(
            kind="user",
            person=Person(display_name=str(claims.get("name") or email), email=email),
            token=token.strip(),
        )
    if validator is None:
        return Caller(kind="development", person=DEV)
    return guest(guest_session)


class DirectoryUnavailable(Exception):
    def __init__(self, consent_required: bool):
        super().__init__("consent_required" if consent_required else "unavailable")
        self.consent_required = consent_required


Origin = Literal["directory", "guest", "development"]


class Directory(Protocol):
    @property
    def origin(self) -> Origin:
        """Where profiles come from, as the profile card states it."""
        ...

    async def profile(self, caller: Caller) -> UserProfile: ...


class StubDirectory:
    """The Development stand-in for Graph."""

    origin: Origin = "development"

    async def profile(self, caller: Caller) -> UserProfile:
        return UserProfile(
            display_name=DEV.display_name,
            email=DEV.email,
            department="IT",
            manager=Person(
                display_name="Alex Manager", email="alex.manager@example.com"
            ),
        )


CONSENT_MARKERS = ("AADSTS65001", "AADSTS90094", "has not consented")


def consent_missing(text: str) -> bool:
    return any(marker.lower() in text.lower() for marker in CONSENT_MARKERS)


class GraphDirectory:
    """Graph ``/me`` with the manager, read on the caller's behalf."""

    origin: Origin = "directory"
    SELECT = "me?$select=displayName,mail,department&$expand=manager($select=displayName,mail)"

    def __init__(
        self, entra: EntraSettings, graph_base: str = "https://graph.microsoft.com/v1.0"
    ):
        import msal

        self.entra = entra
        self.graph_base = graph_base
        if entra.credential_source == "SignedAssertionFromManagedIdentity":
            credential = {"client_assertion": self._managed_identity_assertion}
        elif entra.client_secret:
            credential = entra.client_secret
        else:
            raise ValueError(
                "AzureAd__ClientCredentials__0 must name a managed identity or a client secret"
            )
        self.app = msal.ConfidentialClientApplication(
            entra.client_id, authority=entra.authority, client_credential=credential
        )
        self._mi_credential = None

    def _managed_identity_assertion(self) -> str:
        # The managed identity's token for the token-exchange audience is the
        # client assertion; the app trusts it through a federated credential.
        from azure.identity import ManagedIdentityCredential

        if self._mi_credential is None:
            self._mi_credential = ManagedIdentityCredential(
                client_id=self.entra.managed_identity_client_id or None
            )
        return self._mi_credential.get_token(
            "api://AzureADTokenExchange/.default"
        ).token

    def _exchange(self, user_token: str) -> str:
        result = self.app.acquire_token_on_behalf_of(
            user_assertion=user_token, scopes=["https://graph.microsoft.com/User.Read"]
        )
        if "access_token" not in result:
            detail = f"{result.get('error')} {result.get('error_description')}"
            raise DirectoryUnavailable(consent_missing(detail))
        return result["access_token"]

    async def profile(self, caller: Caller) -> UserProfile:
        if caller.kind != "user" or not caller.token:
            raise DirectoryUnavailable(False)
        try:
            graph_token = await asyncio.to_thread(self._exchange, caller.token)
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.get(
                    f"{self.graph_base}/{self.SELECT}",
                    headers={"Authorization": f"Bearer {graph_token}"},
                )
            response.raise_for_status()
            me = response.json()
        except DirectoryUnavailable:
            raise
        except Exception as error:
            raise DirectoryUnavailable(consent_missing(str(error))) from error
        manager = me.get("manager")
        return UserProfile(
            display_name=me.get("displayName") or "",
            email=me.get("mail") or "",
            department=me.get("department"),
            manager=(
                Person(
                    display_name=manager.get("displayName") or "",
                    email=manager.get("mail") or "",
                )
                if manager
                else None
            ),
        )


GUEST_PROFILE = UserProfile(display_name=GUEST.display_name, email=GUEST.email)
