"""Runs the graph for one turn: the event stream, and the plain answer.

Each turn is its own LangGraph thread (the run id). The conversation's
earlier turns arrive with the request, so no conversation state lives in
the process and a cold start loses nothing but a pending ticket draft.
A run that ends on a ticket draft keeps its checkpoint, in memory, until
the person decides or ``DRAFT_TTL_SECONDS`` passes; every other run's
checkpoint is deleted when it ends. The container scales to zero, so a
draft can also expire with the replica: the resume then answers
``draft_expired`` and the interface offers to open the ticket directly.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from .. import contract as c
from .graph import Deps, build

logger = logging.getLogger(__name__)

DRAFT_TTL_SECONDS = 30 * 60


class AgentRunner:
    def __init__(self) -> None:
        self.checkpointer = InMemorySaver()
        self.graph = build(self.checkpointer)
        self._pending: dict[str, float] = {}

    def _config(self, run_id: str, deps: Deps) -> RunnableConfig:
        return {
            "configurable": {"thread_id": run_id, "deps": deps},
            "recursion_limit": 24,
        }

    def _prune(self) -> None:
        cutoff = time.monotonic() - DRAFT_TTL_SECONDS
        for run_id, at in list(self._pending.items()):
            if at < cutoff:
                self.checkpointer.delete_thread(run_id)
                del self._pending[run_id]

    async def stream(self, request: c.ChatRequest, deps: Deps) -> AsyncIterator[Any]:
        """The turn's contract events, in order."""
        self._prune()
        thread_id = request.thread_id or f"thread-{uuid.uuid4().hex[:12]}"
        if request.resume is not None:
            run_id = request.resume.run_id
            config = self._config(run_id, deps)
            yield c.RunStartedEvent(
                type="RUN_STARTED", thread_id=thread_id, run_id=run_id
            )
            snapshot = (
                await self.graph.aget_state(config) if run_id in self._pending else None
            )
            if snapshot is None or not snapshot.next:
                yield c.RunErrorEvent(
                    type="RUN_ERROR",
                    code="draft_expired",
                    message="This draft has expired. You can open the ticket directly from the form.",
                )
                return
            del self._pending[run_id]
            decision = request.resume.model_dump(by_alias=False, exclude={"run_id"})
            graph_input: Any = Command(resume=decision)
        else:
            run_id = f"run-{uuid.uuid4().hex}"
            config = self._config(run_id, deps)
            yield c.RunStartedEvent(
                type="RUN_STARTED", thread_id=thread_id, run_id=run_id
            )
            graph_input = {
                "mode": "chat",
                "question": (request.message or "").strip(),
                "history": [turn.model_dump() for turn in (request.history or [])][
                    -12:
                ],
                "llm_calls": 0,
                "rounds": 0,
            }
        interrupted = False
        try:
            async for mode, chunk in self.graph.astream(
                graph_input, config, stream_mode=["custom", "updates"]
            ):
                if mode == "custom":
                    yield chunk
                elif isinstance(chunk, dict) and "__interrupt__" in chunk:
                    interrupted = True
        except Exception as error:
            logger.exception("run %s failed", run_id)
            self.checkpointer.delete_thread(run_id)
            unavailable = type(error).__module__.startswith(
                ("openai", "httpx", "azure")
            )
            yield c.RunErrorEvent(
                type="RUN_ERROR",
                code="model_unavailable" if unavailable else "failed",
                message="Something went wrong while answering. Try again in a moment.",
            )
            return
        state = (await self.graph.aget_state(config)).values
        if interrupted:
            self._pending[run_id] = time.monotonic()
        else:
            self.checkpointer.delete_thread(run_id)
        yield c.RunFinishedEvent(
            type="RUN_FINISHED",
            thread_id=thread_id,
            run_id=run_id,
            outcome="interrupt" if interrupted else "success",
            llm_calls=state.get("llm_calls", 0),
        )

    async def answer(self, question: str, deps: Deps) -> c.Answer:
        """The knowledge path alone, for /api/answers and evaluation."""
        run_id = f"answer-{uuid.uuid4().hex}"
        config = self._config(run_id, deps)
        try:
            state = await self.graph.ainvoke(
                {
                    "mode": "answers",
                    "question": question.strip(),
                    "history": [],
                    "llm_calls": 0,
                    "rounds": 0,
                },
                config,
            )
        finally:
            self.checkpointer.delete_thread(run_id)
        sources = [c.Source.model_validate(s) for s in state.get("sources", [])]
        citations: list[c.Citation] = []
        for source in sources:
            if all(cite.url != source.url for cite in citations):
                citations.append(c.Citation(title=source.title, url=source.url))
        chunks = [c.RetrievedChunk(title=s.title, content=s.passage) for s in sources]
        return c.Answer(
            text=state.get("answer", ""),
            citations=citations,
            chunks=chunks,
            sources=sources,
        )
