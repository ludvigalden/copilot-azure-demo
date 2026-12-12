"""Builders for the contract's chat events, and a timed activity helper.

Nodes write contract models straight to LangGraph's custom stream; the
HTTP layer serializes them as server-sent events. Every event the client
can receive is therefore a type generated from the OpenAPI document.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from typing import Any

from langgraph.config import get_stream_writer

from .. import contract as c

Writer = Callable[[Any], None]


def writer() -> Writer:
    try:
        return get_stream_writer()
    except RuntimeError:  # outside a streaming run
        return lambda _event: None


def ui(component) -> c.UiEvent:
    return c.UiEvent(type="CUSTOM", name="ui", value=component)


class Step:
    """One visible activity: emits running, then done or error with timing."""

    def __init__(
        self, write: Writer, kind: str, label: str, step_id: str | None = None
    ):
        self.write = write
        self.id = step_id or f"{kind}-{uuid.uuid4().hex[:8]}"
        self.kind = kind
        self.label = label
        self.started = time.perf_counter()
        self._emit("running")

    def _emit(self, status: str, **fields: Any) -> None:
        activity = c.Activity.model_validate(
            {
                "id": self.id,
                "kind": self.kind,
                "label": self.label,
                "status": status,
                **fields,
            }
        )
        self.write(c.ActivityEvent(type="CUSTOM", name="activity", value=activity))

    def done(
        self,
        detail: str | None = None,
        count: int | None = None,
        queries: list[str] | None = None,
    ) -> None:
        elapsed = int((time.perf_counter() - self.started) * 1000)
        self._emit(
            "done",
            detail=detail,
            count=count,
            duration_ms=elapsed,
            queries=queries or None,
        )

    def error(self, detail: str) -> None:
        elapsed = int((time.perf_counter() - self.started) * 1000)
        self._emit("error", detail=detail, duration_ms=elapsed)


class TextStream:
    """One assistant message streamed as start, content deltas and end."""

    def __init__(self, write: Writer):
        self.write = write
        self.id = f"msg-{uuid.uuid4().hex[:10]}"
        self.started = False
        self.text = ""

    def delta(self, piece: str) -> None:
        if not piece:
            return
        if not self.started:
            self.write(
                c.TextMessageStartEvent(
                    type="TEXT_MESSAGE_START", message_id=self.id, role="assistant"
                )
            )
            self.started = True
        self.text += piece
        self.write(
            c.TextMessageContentEvent(
                type="TEXT_MESSAGE_CONTENT", message_id=self.id, delta=piece
            )
        )

    def say(self, text: str) -> None:
        self.delta(text)
        self.end()

    def end(self) -> None:
        if self.started:
            self.write(
                c.TextMessageEndEvent(type="TEXT_MESSAGE_END", message_id=self.id)
            )
            self.started = False
