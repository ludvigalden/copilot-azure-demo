"""Configuration, read from the environment (ADR 0003).

The variable names are the ones the ASP.NET Core API read, so the
Terraform-published app settings carry over unchanged: ``__`` separates
the levels of a section (``AzureAd__ClientId``). The presence of a value
selects the real implementation; its absence selects a stand-in, which is
allowed only in Development. Outside Development a missing value is a
startup error, never a silent fallback.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

DEFAULT_INDEX_NAME = "kb"
DEFAULT_CHAT_DEPLOYMENT = "chat"
DEFAULT_KB_URL = "https://github.com/ludvigalden/copilot-azure-demo/blob/main/kb/"
REPO_ROOT = Path(__file__).resolve().parents[4]


class ConfigurationError(RuntimeError):
    """The environment does not describe a runnable deployment."""


@dataclass(frozen=True)
class EntraSettings:
    """The API's own app registration and its Graph on-behalf-of credential."""

    tenant_id: str
    client_id: str
    scope: str
    instance: str = "https://login.microsoftonline.com/"
    # SignedAssertionFromManagedIdentity (deployed) or ClientSecret (local).
    credential_source: str = ""
    managed_identity_client_id: str = ""
    client_secret: str = ""

    @property
    def authority(self) -> str:
        return f"{self.instance.rstrip('/')}/{self.tenant_id}"

    @property
    def issuer(self) -> str:
        return f"{self.authority}/v2.0"


@dataclass(frozen=True)
class ServiceNowSettings:
    instance_url: str
    username: str = ""
    password: str = ""


@dataclass(frozen=True)
class Settings:
    development: bool
    entra: EntraSettings | None
    bot_app_id: str
    bot_audiences: tuple[str, ...]
    bot_tenant_id: str
    tickets_service_uri: str
    servicenow: ServiceNowSettings | None
    openai_endpoint: str
    chat_deployment: str
    search_endpoint: str
    index_name: str
    knowledge_base_path: Path
    # Where the stand-in's citations link: the articles on GitHub's default
    # branch (the deployed index pins a commit instead).
    knowledge_base_url: str = DEFAULT_KB_URL
    rate_limit_permits: int = 20
    rate_limit_window_seconds: float = 60.0
    static_dir: Path | None = None

    @property
    def semantic_configuration(self) -> str:
        # The index's semantic configuration is named after the index.
        return f"{self.index_name}-semantic"

    @property
    def stand_in_model(self) -> bool:
        return not self.openai_endpoint

    @property
    def stand_in_search(self) -> bool:
        return not self.search_endpoint


def _get(env: Mapping[str, str], key: str, default: str = "") -> str:
    return (env.get(key) or default).strip()


def load(env: Mapping[str, str] | None = None) -> Settings:
    """Read and validate the settings; raise on a fail-closed combination."""
    env = os.environ if env is None else env
    environment = _get(env, "APP_ENVIRONMENT", "Production")
    development = environment.lower() == "development"

    bot_app_id = _get(env, "AZURE_CLIENT_ID")
    entra: EntraSettings | None = None
    client_id = _get(env, "AzureAd__ClientId")
    audiences: tuple[str, ...] = ()
    if client_id:
        tenant_id = _get(env, "AzureAd__TenantId")
        if not tenant_id:
            raise ConfigurationError(
                "AzureAd__TenantId is required with AzureAd__ClientId."
            )
        entra = EntraSettings(
            tenant_id=tenant_id,
            client_id=client_id,
            scope=_get(env, "AzureAd__Scope", f"api://{client_id}/access_as_user"),
            instance=_get(
                env, "AzureAd__Instance", "https://login.microsoftonline.com/"
            ),
            credential_source=_get(env, "AzureAd__ClientCredentials__0__SourceType"),
            managed_identity_client_id=_get(
                env, "AzureAd__ClientCredentials__0__ManagedIdentityClientId"
            ),
            client_secret=_get(env, "AzureAd__ClientCredentials__0__ClientSecret"),
        )
        listed = tuple(
            value
            for index in range(8)
            if (value := _get(env, f"TokenValidation__Audiences__{index}"))
        )
        audiences = listed or ((bot_app_id,) if bot_app_id else ())
        if not audiences:
            raise ConfigurationError(
                "TokenValidation__Audiences or AZURE_CLIENT_ID is required for bot token validation."
            )
    elif not development:
        raise ConfigurationError("AzureAd__ClientId is required outside Development.")

    tickets_uri = _get(env, "Tickets__ServiceUri")
    servicenow_url = _get(env, "ServiceNow__InstanceUrl")
    servicenow = (
        ServiceNowSettings(
            instance_url=servicenow_url,
            username=_get(env, "ServiceNow__Username"),
            password=_get(env, "ServiceNow__Password"),
        )
        if servicenow_url
        else None
    )
    if not servicenow and not tickets_uri and not development:
        raise ConfigurationError("Tickets__ServiceUri is required outside Development.")

    openai_endpoint = _get(env, "OpenAI__Endpoint")
    search_endpoint = _get(env, "Search__Endpoint")
    if not development and not (openai_endpoint and search_endpoint):
        raise ConfigurationError(
            "No answer provider is configured: OpenAI__Endpoint and Search__Endpoint are required outside Development."
        )

    kb = _get(env, "KnowledgeBase__Path")
    static = _get(env, "STATIC_DIR")
    return Settings(
        development=development,
        entra=entra,
        bot_app_id=bot_app_id,
        bot_audiences=audiences,
        bot_tenant_id=_get(
            env, "TokenValidation__TenantId", entra.tenant_id if entra else ""
        ),
        tickets_service_uri=tickets_uri,
        servicenow=servicenow,
        openai_endpoint=openai_endpoint,
        chat_deployment=_get(env, "OpenAI__DeploymentName", DEFAULT_CHAT_DEPLOYMENT),
        search_endpoint=search_endpoint,
        index_name=_get(env, "Search__IndexName", DEFAULT_INDEX_NAME),
        knowledge_base_path=Path(kb) if kb else REPO_ROOT / "kb",
        knowledge_base_url=_get(env, "KnowledgeBase__BaseUrl", DEFAULT_KB_URL),
        rate_limit_permits=int(_get(env, "RateLimit__PermitLimit", "20")),
        rate_limit_window_seconds=float(_get(env, "RateLimit__WindowSeconds", "60")),
        static_dir=Path(static) if static else None,
    )
