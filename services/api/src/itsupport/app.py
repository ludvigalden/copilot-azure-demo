"""The FastAPI application: the contract's endpoints, the bot, the SPA.

``create_app`` wires implementations from configuration (ADR 0003); the
tests pass their own stores and directory through ``Overrides``.
"""

from __future__ import annotations

import logging
import os
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from microsoft_agents.hosting.fastapi import (
    jwt_authorization_decorator,
    start_agent_process,
)

from . import contract as c
from .agent.graph import Deps
from .agent.runner import AgentRunner
from .bot import build_bot
from .identity import (
    GUEST_PROFILE,
    Caller,
    Directory,
    DirectoryUnavailable,
    GraphDirectory,
    StubDirectory,
    TokenValidator,
    Unauthorized,
    guest,
    resolve_caller,
)
from .knowledge import AzureSearcher, LocalSearcher, Searcher
from .llm import StandInChatModel, azure_chat_model
from .settings import Settings
from .tickets import ServiceNowTicketStore, TableTicketStore, TicketStore

logger = logging.getLogger(__name__)


class RateLimiter:
    """A fixed window per client address (ADR 0006).

    The ingress is the only peer, so the rightmost X-Forwarded-For entry
    (the one it appended) is the client; a client-supplied entry to its
    left is never honored.
    """

    def __init__(self, permits: int, window: float, clock=time.monotonic):
        self.permits = permits
        self.window = window
        self.clock = clock
        self.buckets: dict[str, tuple[float, int]] = {}

    @staticmethod
    def client(request: Request) -> str:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            rightmost = forwarded.split(",")[-1].strip()
            if rightmost:
                return rightmost
        return request.client.host if request.client else "unknown"

    def allow(self, request: Request) -> bool:
        key = self.client(request)
        now = self.clock()
        start, used = self.buckets.get(key, (now, 0))
        if now - start >= self.window:
            start, used = now, 0
        if used >= self.permits:
            return False
        self.buckets[key] = (start, used + 1)
        if len(self.buckets) > 10_000:
            self.buckets = {
                k: v for k, v in self.buckets.items() if now - v[0] < self.window
            }
        return True


class TooManyRequests(Exception):
    pass


@dataclass
class Overrides:
    """Test seams: replace what configuration would otherwise select."""

    tickets: TicketStore | None = None
    directory: Directory | None = None
    searcher: Searcher | None = None
    model: Any = None
    key_resolver: Any = None


def create_app(settings: Settings, overrides: Overrides | None = None) -> FastAPI:
    overrides = overrides or Overrides()
    app = FastAPI(
        title="IT Support API", docs_url=None, redoc_url=None, openapi_url=None
    )

    validator = (
        TokenValidator(settings.entra, overrides.key_resolver)
        if settings.entra
        else None
    )

    if overrides.directory is not None:
        directory = overrides.directory
    elif settings.entra:
        directory = GraphDirectory(settings.entra)
    else:
        directory = StubDirectory()

    if overrides.tickets is not None:
        tickets: TicketStore = overrides.tickets
    elif settings.servicenow:
        tickets = ServiceNowTicketStore(
            settings.servicenow.instance_url,
            settings.servicenow.username,
            settings.servicenow.password,
        )
    elif settings.tickets_service_uri:
        tickets = TableTicketStore.for_endpoint(settings.tickets_service_uri)
    else:
        tickets = TableTicketStore.for_azurite()

    if overrides.searcher is not None:
        searcher: Searcher = overrides.searcher
    elif settings.stand_in_search:
        searcher = LocalSearcher.from_directory(
            settings.knowledge_base_path, settings.knowledge_base_url
        )
    else:
        searcher = AzureSearcher.create(
            settings.search_endpoint,
            settings.index_name,
            settings.semantic_configuration,
        )

    if overrides.model is not None:
        model = overrides.model
    elif settings.stand_in_model:
        delay = float(os.environ.get("STANDIN_STREAM_DELAY_MS", "0")) / 1000
        model = StandInChatModel(stream_delay=delay)
    else:
        model = azure_chat_model(settings.openai_endpoint, settings.chat_deployment)

    runner = AgentRunner()
    limiter = RateLimiter(
        settings.rate_limit_permits, settings.rate_limit_window_seconds
    )

    def deps(caller: Caller) -> Deps:
        return Deps(
            model=model,
            searcher=searcher,
            tickets=tickets,
            directory=directory,
            caller=caller,
        )

    app.state.runner = runner
    app.state.tickets = tickets

    @app.exception_handler(Unauthorized)
    async def unauthorized(_request: Request, _error: Unauthorized):
        return Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})

    @app.exception_handler(TooManyRequests)
    async def too_many(_request: Request, _error: TooManyRequests):
        return Response(status_code=429)

    @app.exception_handler(RequestValidationError)
    async def malformed(_request: Request, error: RequestValidationError):
        return JSONResponse(status_code=400, content={"detail": "malformed request"})

    async def guarded(request: Request, session: str | None) -> Caller:
        # The limiter runs before the authentication decision, so a
        # rejected credential spends a permit like any other request.
        if not limiter.allow(request):
            raise TooManyRequests()
        return await resolve_caller(
            request.headers.get("authorization"), session, validator
        )

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/config")
    async def get_config() -> c.ClientConfig:
        if not settings.entra:
            return c.ClientConfig(auth=None)
        return c.ClientConfig(
            auth=c.AuthConfig(
                client_id=settings.entra.client_id,
                tenant_id=settings.entra.tenant_id,
                scope=settings.entra.scope,
            )
        )

    @app.get("/api/me")
    async def get_my_profile(request: Request):
        caller = await guarded(request, None)
        if caller.kind == "guest":
            return _json(GUEST_PROFILE)
        try:
            return _json(await directory.profile(caller))
        except DirectoryUnavailable as error:
            code = "consent_required" if error.consent_required else "unavailable"
            return _json(c.ProfileUnavailable(code=code), 503)

    @app.post("/api/answers")
    async def answer_question(request: Request, body: c.AnswerRequest):
        caller = await guarded(request, None)
        return _json(await runner.answer(body.question, deps(caller)))

    @app.get("/api/tickets")
    async def list_my_tickets(
        request: Request,
        x_guest_session: str | None = Header(default=None, max_length=64),
    ):
        caller = await guarded(request, x_guest_session)
        scope = "guest_session" if caller.kind == "guest" else "caller"
        return _json(c.TicketList(tickets=await tickets.list(caller), scope=scope))

    @app.post("/api/tickets", status_code=201)
    async def create_ticket(
        request: Request,
        body: c.CreateTicketRequest,
        x_guest_session: str | None = Header(default=None, max_length=64),
    ):
        caller = await guarded(request, x_guest_session)
        ticket = await tickets.create(
            caller, body.short_description, body.description, body.urgency or "normal"
        )
        return _json(ticket, 201)

    @app.get("/api/tickets/{number}")
    async def get_ticket(
        request: Request,
        number: str,
        x_guest_session: str | None = Header(default=None, max_length=64),
    ):
        caller = await guarded(request, x_guest_session)
        ticket = await tickets.get(caller, number.upper()[:32])
        if ticket is None:
            return Response(status_code=404)
        return _json(ticket)

    @app.post("/api/chat")
    async def chat(
        request: Request,
        body: c.ChatRequest,
        x_guest_session: str | None = Header(default=None, max_length=64),
    ):
        caller = await guarded(request, x_guest_session)
        if body.resume is None and not (body.message or "").strip():
            return JSONResponse(
                status_code=400, content={"detail": "message or resume is required"}
            )

        async def events() -> AsyncIterator[str]:
            async for event in runner.stream(body, deps(caller)):
                yield f"data: {event.model_dump_json(by_alias=True, exclude_none=True)}\n\n"

        return StreamingResponse(
            events(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # The Bot Framework door: the same knowledge path, a guest caller.
    async def bot_answer(question: str) -> c.Answer:
        return await runner.answer(question, deps(guest(None)))

    agent, adapter, bot_auth = build_bot(
        settings, bot_answer, tickets, directory, settings.development
    )
    app.state.agent_configuration = bot_auth

    @app.post("/api/bot/messages")
    @jwt_authorization_decorator
    async def bot_messages(request: Request):
        return await start_agent_process(request, agent, adapter)

    static = settings.static_dir
    if static and (static / "index.html").exists():
        app.mount("/assets", StaticFiles(directory=static / "assets"), name="assets")
        index = static / "index.html"

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str):
            candidate = (static / path).resolve()
            if path and candidate.is_file() and static.resolve() in candidate.parents:
                return FileResponse(candidate)
            if path.startswith("api/"):
                return Response(status_code=404)
            return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app


def _json(model: Any, status: int = 200) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content=model.model_dump(mode="json", by_alias=True, exclude_none=False),
    )
