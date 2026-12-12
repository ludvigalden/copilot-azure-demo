"""The agent graph (LangGraph).

One turn, as nodes:

    chat:     route ─┬─ (text only) ───────────────────────────────────── END
                     └─ act ─┬─ rewrite → retrieve → grade ─┬─ answer ─┬─ END
                             │              ▲               │          └─ draft → confirm → END
                             │              └── refine ◄────┘ (not sufficient, once)
                             ├─ draft → confirm (interrupt: the person confirms or cancels) → END
                             └─ END (profile, tickets, service status)
    answers:  rewrite → retrieve → grade ─┬─ answer → END
                                ▲         │
                                └ refine ◄┘

``route`` is the one tool-choosing model call: the model picks tools
(knowledge search, profile, tickets, service status, a ticket draft) and
``act`` runs them. Knowledge search is agentic retrieval: the question is
rewritten into several queries, searched hybrid, reranked, and the
passages are graded; when they do not answer the question the search runs
once more with a refined query. A ticket is only ever created after the
person confirms the draft the graph interrupts on. Model calls per turn
are capped (``prompts.MAX_LLM_CALLS_PER_TURN``); when the cap is reached
the graph answers from what it has instead of calling the model again.

Every node writes the contract's events (visible steps, text, interface
components) to the custom stream as it works.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Literal, Required, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from pydantic import BaseModel, Field

from .. import contract as c
from ..identity import GUEST_PROFILE, Caller, Directory, DirectoryUnavailable
from ..knowledge import Passage, Searcher
from ..tickets import TicketStore
from . import prompts as p
from .events import Step, TextStream, ui, writer

# --- Tools the router may call ------------------------------------------------


class search_knowledge_base(BaseModel):
    """Search the company's IT knowledge base for how-to and troubleshooting answers."""

    query: str = Field(description="A standalone search query for the question.")


class get_my_profile(BaseModel):
    """Show the signed-in person's directory profile: name, email, department and manager."""


class list_my_tickets(BaseModel):
    """List the person's IT tickets, newest first."""


class get_ticket(BaseModel):
    """Look up one of the person's tickets by its number (IT-yyyyMMdd-XXXX)."""

    number: str


class draft_ticket(BaseModel):
    """Draft an IT ticket for the person to review. Nothing is created until they confirm."""

    short_description: str = Field(
        max_length=160, description="One-line summary of the problem."
    )
    description: str = Field(
        description="What happened, what was tried, and any error text."
    )
    urgency: Literal["low", "normal", "high"] = "normal"


class check_service_status(BaseModel):
    """Check whether company IT services (email, Teams, VPN, Wi-Fi, printing, intranet) are degraded."""

    services: list[str] = Field(
        default_factory=list, description="The services asked about; empty for all."
    )


TOOLS = [
    search_knowledge_base,
    get_my_profile,
    list_my_tickets,
    get_ticket,
    draft_ticket,
    check_service_status,
]
TOOL_LABELS = {
    "search_knowledge_base": "Searching the knowledge base",
    "get_my_profile": "Reading your directory profile",
    "list_my_tickets": "Listing your tickets",
    "get_ticket": "Looking up the ticket",
    "draft_ticket": "Drafting a ticket",
    "check_service_status": "Checking service status",
}

# Service health is demo data in this deployment: the tenant's real service
# health needs an admin-consented Graph permission the demo does not hold.
# The interface labels it as demo data wherever it is shown.
DEMO_SERVICE_HEALTH = [
    c.ServiceHealth(
        service="Outlook and email",
        status="operational",
        summary="No known issues.",
    ),
    c.ServiceHealth(
        service="Microsoft Teams",
        status="operational",
        summary="No known issues.",
    ),
    c.ServiceHealth(
        service="VPN",
        status="operational",
        summary="No known issues.",
    ),
    c.ServiceHealth(
        service="SharePoint and intranet",
        status="operational",
        summary="No known issues.",
    ),
    c.ServiceHealth(
        service="Office Wi-Fi",
        status="operational",
        summary="No known issues.",
    ),
    c.ServiceHealth(
        service="Printing",
        status="degraded",
        summary="Third-floor printers are slow to release jobs; facilities are on it.",
    ),
]


@dataclass
class Deps:
    """What a turn runs against; selected by configuration (ADR 0003)."""

    model: BaseChatModel
    searcher: Searcher
    tickets: TicketStore
    directory: Directory
    caller: Caller


class TurnState(TypedDict, total=False):
    mode: Required[Literal["chat", "answers"]]
    question: Required[str]
    history: list[dict[str, str]]
    llm_calls: int
    reply: str
    tool_calls: list[dict[str, Any]]
    query: str
    queries: list[str]
    rounds: int
    candidates: list[dict[str, Any]]
    relevant: list[str]
    sufficient: bool
    refined_query: str
    follow_ups: list[str]
    answer: str
    sources: list[dict[str, Any]]
    draft: dict[str, Any] | None
    ticket: dict[str, Any] | None


def deps_of(config: RunnableConfig) -> Deps:
    return config.get("configurable", {})["deps"]


def run_id_of(config: RunnableConfig) -> str:
    return config.get("configurable", {})["thread_id"]


def _history(state: TurnState) -> list:
    messages = []
    for turn in state.get("history", [])[-12:]:
        cls = HumanMessage if turn.get("role") == "user" else AIMessage
        messages.append(cls(content=turn.get("text", "")[:2000]))
    return messages


def _calls_left(state: TurnState) -> int:
    return p.MAX_LLM_CALLS_PER_TURN - state.get("llm_calls", 0)


def _json(text: str) -> dict[str, Any]:
    match = re.search(r"\{.*\}", text, re.DOTALL)
    try:
        value = json.loads(match.group(0)) if match else {}
    except json.JSONDecodeError:
        value = {}
    return value if isinstance(value, dict) else {}


def _passage(data: dict[str, Any]) -> Passage:
    return Passage(**data)


def _block(key: str, passage: Passage, chars: int | None = None) -> str:
    text = passage.text if chars is None else passage.text[:chars]
    return f"[{key}] {passage.title} — {passage.section or 'Overview'}\n{text}"


# --- Nodes ----------------------------------------------------------------------


async def route(state: TurnState, config: RunnableConfig) -> dict[str, Any]:
    deps = deps_of(config)
    write = writer()
    step = Step(write, "understand", "Understanding your request")
    llm = deps.model.bind_tools(TOOLS).bind(max_tokens=p.MAX_ROUTE_TOKENS)
    messages = [
        SystemMessage(p.ROUTE_PROMPT),
        *_history(state),
        HumanMessage(state["question"]),
    ]
    text = TextStream(write)
    merged = None
    async for chunk in llm.astream(messages):
        merged = chunk if merged is None else merged + chunk
        if isinstance(chunk.content, str):
            text.delta(chunk.content)
    text.end()
    calls = [
        {
            "name": call["name"],
            "args": call.get("args") or {},
            "id": call.get("id") or f"call-{i}",
        }
        for i, call in enumerate(getattr(merged, "tool_calls", None) or [])
        if call["name"] in TOOL_LABELS
    ]
    step.done(
        detail=", ".join(TOOL_LABELS[call["name"]].lower() for call in calls)
        or "answering directly",
        count=len(calls),
    )
    return {
        "tool_calls": calls,
        "reply": text.text,
        "llm_calls": state.get("llm_calls", 0) + 1,
    }


def _health(services: list[str]) -> list[c.ServiceHealth]:
    wanted = [s.lower() for s in services]

    def asked(row: c.ServiceHealth) -> bool:
        name = row.service.lower()
        return any(w in name or name in w for w in wanted)

    return [row for row in DEMO_SERVICE_HEALTH if asked(row)] or DEMO_SERVICE_HEALTH


async def act(state: TurnState, config: RunnableConfig) -> dict[str, Any]:
    deps = deps_of(config)
    write = writer()
    notes: list[str] = []
    update: dict[str, Any] = {"draft": None}
    for call in state.get("tool_calls", []):
        name, args = call["name"], call["args"]
        if name == "search_knowledge_base":
            update["query"] = str(args.get("query") or state["question"])
            continue
        write(
            c.ToolCallStartEvent(
                type="TOOL_CALL_START", tool_call_id=call["id"], tool_call_name=name
            )
        )
        step = Step(write, "tool", TOOL_LABELS[name])
        try:
            if name == "get_my_profile":
                if deps.caller.kind == "guest":
                    write(
                        ui(
                            c.ProfileCardUi(
                                component="profile_card",
                                profile=GUEST_PROFILE,
                                origin="guest",
                            )
                        )
                    )
                    notes.append(
                        "You're browsing as a guest; sign in to see your directory profile and manager."
                    )
                    step.done(detail="guest profile")
                else:
                    try:
                        profile = await deps.directory.profile(deps.caller)
                    except DirectoryUnavailable as error:
                        step.error(
                            "directory consent missing"
                            if error.consent_required
                            else "directory unavailable"
                        )
                        notes.append(
                            "Your profile needs a one-time admin consent for directory access."
                            if error.consent_required
                            else "I couldn't reach the directory just now. Try again in a moment."
                        )
                        continue
                    write(
                        ui(
                            c.ProfileCardUi(
                                component="profile_card",
                                profile=profile,
                                origin=deps.directory.origin,
                            )
                        )
                    )
                    manager = (
                        f" Your manager is {profile.manager.display_name}."
                        if profile.manager
                        else ""
                    )
                    notes.append(f"Here's your profile from the directory.{manager}")
                    step.done(detail=profile.display_name)
            elif name == "list_my_tickets":
                tickets = await deps.tickets.list(deps.caller)
                scope = "guest_session" if deps.caller.kind == "guest" else "caller"
                write(
                    ui(
                        c.TicketTableUi(
                            component="ticket_table", tickets=tickets, scope=scope
                        )
                    )
                )
                step.done(detail=f"{len(tickets)} found", count=len(tickets))
                if tickets:
                    open_count = sum(
                        t.status in ("new", "in_progress", "on_hold") for t in tickets
                    )
                    count = (
                        "1 ticket" if len(tickets) == 1 else f"{len(tickets)} tickets"
                    )
                    notes.append(f"You have {count}, {open_count} of them open.")
                elif deps.caller.kind == "guest":
                    notes.append(
                        "No tickets from this guest session yet. Sign in to see tickets under your name."
                    )
                else:
                    notes.append("You have no tickets yet.")
            elif name == "get_ticket":
                number = str(args.get("number", "")).upper()
                ticket = await deps.tickets.get(deps.caller, number)
                if ticket is None:
                    step.done(detail="not found", count=0)
                    notes.append(f"I can't find a ticket {number} of yours.")
                else:
                    write(
                        ui(
                            c.TicketTableUi(
                                component="ticket_table",
                                tickets=[ticket],
                                scope="caller"
                                if deps.caller.kind != "guest"
                                else "guest_session",
                            )
                        )
                    )
                    step.done(detail=ticket.status.replace("_", " "), count=1)
                    notes.append(
                        f"{ticket.number} is {ticket.status.replace('_', ' ')}."
                    )
            elif name == "check_service_status":
                rows = _health(list(args.get("services") or []))
                write(
                    ui(
                        c.ServiceStatusUi(
                            component="service_status", services=rows, demo_data=True
                        )
                    )
                )
                degraded = [r for r in rows if r.status != "operational"]
                step.done(
                    detail=f"{len(degraded)} degraded (demo data)", count=len(rows)
                )
                notes.append(
                    "Service status below is demo data. "
                    + (
                        "; ".join(f"{r.service}: {r.summary}" for r in degraded)
                        if degraded
                        else "Everything you asked about is operational."
                    )
                )
            elif name == "draft_ticket":
                short = str(args.get("short_description") or state["question"])[:160]
                update["draft"] = {
                    "short_description": short,
                    "description": str(args.get("description") or state["question"])[
                        :4000
                    ],
                    "urgency": args.get("urgency")
                    if args.get("urgency") in ("low", "normal", "high")
                    else "normal",
                    "owner": deps.caller.owner_key,
                    "caller_kind": deps.caller.kind,
                }
                step.done(detail=short)
        finally:
            write(c.ToolCallEndEvent(type="TOOL_CALL_END", tool_call_id=call["id"]))
    if notes and "query" not in update:
        TextStream(write).say(" ".join(notes))
    return update


async def rewrite(state: TurnState, config: RunnableConfig) -> dict[str, Any]:
    deps = deps_of(config)
    write = writer()
    question = state.get("query") or state["question"]
    step = Step(write, "rewrite", "Rewriting the question into search queries")
    conversation = "\n".join(
        f"{t.get('role')}: {t.get('text', '')[:300]}"
        for t in state.get("history", [])[-4:]
    )
    llm = deps.model.bind(
        max_tokens=p.MAX_REWRITE_TOKENS, response_format={"type": "json_object"}
    )
    result = await llm.ainvoke(
        [
            SystemMessage(p.REWRITE_PROMPT),
            HumanMessage(
                f"CONVERSATION:\n{conversation or '(none)'}\nQUESTION: {question}"
            ),
        ]
    )
    queries = [
        str(q).strip()
        for q in _json(str(result.content)).get("queries", [])
        if str(q).strip()
    ]
    queries = list(dict.fromkeys(queries))[:3] or [question]
    step.done(detail=f"{len(queries)} queries", count=len(queries), queries=queries)
    return {"queries": queries, "rounds": 0, "llm_calls": state.get("llm_calls", 0) + 1}


async def retrieve(state: TurnState, config: RunnableConfig) -> dict[str, Any]:
    deps = deps_of(config)
    write = writer()
    rounds = state.get("rounds", 0) + 1
    step = Step(
        write,
        "search",
        "Searching the knowledge base" if rounds == 1 else "Searching again",
    )
    report = await deps.searcher.search(
        state.get("queries") or [state["question"]], top=6
    )
    step.done(
        detail=f"{report.method}: {report.lists} result lists, {report.candidates} candidates",
        count=report.candidates,
    )
    rerank = Step(write, "rerank", "Reranking passages")
    keep = {pid for pid in state.get("relevant", [])}
    earlier = [d for d in state.get("candidates", []) if d["id"] in keep]
    fresh = [p.__dict__ for p in report.passages if p.id not in keep]
    candidates = [*earlier, *fresh]
    rerank.done(
        detail=f"{report.ranker}; top {len(report.passages)} kept",
        count=len(report.passages),
    )
    return {"candidates": candidates, "rounds": rounds}


async def grade(state: TurnState, config: RunnableConfig) -> dict[str, Any]:
    deps = deps_of(config)
    write = writer()
    candidates = [_passage(d) for d in state.get("candidates", [])]
    step = Step(write, "grade", "Checking the passages answer the question")
    if not candidates:
        step.done(detail="no passages found", count=0)
        return {
            "relevant": [],
            "sufficient": False,
            "refined_query": "",
            "follow_ups": [],
        }
    reserve = 1  # the answer call
    if _calls_left(state) <= reserve:
        top = [cand.id for cand in candidates[: p.MAX_SOURCES]]
        step.done(detail="call budget reached; using the top passages", count=len(top))
        return {
            "relevant": top,
            "sufficient": True,
            "refined_query": "",
            "follow_ups": [],
        }
    question = state.get("query") or state["question"]
    blocks = "\n\n".join(
        _block(cand.id, cand, p.GRADE_PASSAGE_CHARS) for cand in candidates
    )
    llm = deps.model.bind(
        max_tokens=p.MAX_GRADE_TOKENS, response_format={"type": "json_object"}
    )
    result = await llm.ainvoke(
        [
            SystemMessage(p.GRADE_PROMPT),
            HumanMessage(f"QUESTION: {question}\n\nPASSAGES:\n{blocks}"),
        ]
    )
    verdict = _json(str(result.content))
    known = {cand.id for cand in candidates}
    relevant = [str(i) for i in verdict.get("relevant", []) if str(i) in known]
    relevant = list(dict.fromkeys(relevant))
    sufficient = bool(verdict.get("sufficient")) and bool(relevant)
    follow_ups = [
        str(f).strip() for f in verdict.get("follow_ups", []) if str(f).strip()
    ][:3]
    detail = f"{len(relevant)} of {len(candidates)} passages answer it"
    if not sufficient:
        detail += "; not enough yet"
    step.done(detail=detail, count=len(relevant))
    return {
        "relevant": relevant,
        "sufficient": sufficient,
        "refined_query": str(verdict.get("refined_query") or "").strip(),
        "follow_ups": follow_ups,
        "llm_calls": state.get("llm_calls", 0) + 1,
    }


def after_grade(state: TurnState) -> str:
    may_search_again = (
        not state.get("sufficient")
        and state.get("rounds", 0) < p.MAX_RETRIEVAL_ROUNDS
        and state.get("refined_query")
        and _calls_left(state) >= 2  # another grade plus the answer
    )
    return "refine" if may_search_again else "answer"


async def refine(state: TurnState, config: RunnableConfig) -> dict[str, Any]:
    write = writer()
    step = Step(write, "refine", "Refining the search")
    queries = [state.get("refined_query") or state["question"]]
    step.done(detail="searching with a refined query", count=1, queries=queries)
    return {"queries": queries}


_STEP_LINE = re.compile(r"^\s*\d+\.\s+(.*)$")


def checklist(passage: Passage) -> list[str]:
    """A passage's numbered list, verbatim apart from Markdown emphasis."""
    steps: list[str] = []
    for line in passage.text.splitlines():
        match = _STEP_LINE.match(line)
        if match:
            steps.append(re.sub(r"[*_`]", "", match.group(1)).strip())
        elif steps and line.startswith("   ") and line.strip():
            steps[-1] += " " + re.sub(r"[*_`]", "", line.strip())
        elif steps and line.strip():
            break
    return steps


async def answer(state: TurnState, config: RunnableConfig) -> dict[str, Any]:
    deps = deps_of(config)
    write = writer()
    candidates = {d["id"]: _passage(d) for d in state.get("candidates", [])}
    chosen = [candidates[i] for i in state.get("relevant", []) if i in candidates][
        : p.MAX_SOURCES
    ]
    chat = state.get("mode") == "chat"
    if not chosen and chat:
        step = Step(write, "answer", "Writing the answer")
        text = (
            "I couldn't find this in the knowledge base. "
            "If it's blocking you, I can open a ticket so the service desk can help."
        )
        TextStream(write).say(text)
        write(
            ui(
                c.FollowUpsUi(
                    component="follow_ups",
                    suggestions=[f"Open a ticket: {state['question'][:120]}"],
                )
            )
        )
        step.done(detail="no grounded answer", count=0)
        return {"answer": text, "sources": []}
    if not chosen:
        # The evaluation path cites what it consulted even when nothing
        # graded relevant; the answer prompt then says there is no answer.
        chosen = list(candidates.values())[: p.MAX_SOURCES]
    sources = [
        c.Source(
            index=n,
            id=passage.id,
            title=passage.title,
            section=passage.section,
            url=passage.url,
            passage=passage.text,
            score=passage.score,
        )
        for n, passage in enumerate(chosen, start=1)
    ]
    if chat and sources:
        write(ui(c.SourcesUi(component="sources", sources=sources)))
    step = Step(write, "answer", "Writing the answer")
    blocks = "\n\n".join(
        _block(str(n), passage) for n, passage in enumerate(chosen, start=1)
    )
    question = state.get("query") or state["question"]
    llm = deps.model.bind(max_tokens=p.MAX_ANSWER_TOKENS)
    text = TextStream(write)
    async for chunk in llm.astream(
        [
            SystemMessage(p.ANSWER_PROMPT),
            HumanMessage(f"SOURCES:\n{blocks}\n\nQUESTION: {question}"),
        ]
    ):
        if isinstance(chunk.content, str):
            text.delta(chunk.content)
    text.end()
    cited = {int(n) for n in re.findall(r"\[(\d+)\]", text.text)}
    if chat:
        for source, passage in zip(sources, chosen, strict=True):
            steps = checklist(passage)
            if steps and (source.index in cited or not cited):
                write(
                    ui(
                        c.ChecklistUi(
                            component="checklist",
                            title=passage.section or passage.title,
                            steps=steps,
                            source_index=source.index,
                        )
                    )
                )
                break
        if follow_ups := state.get("follow_ups"):
            write(ui(c.FollowUpsUi(component="follow_ups", suggestions=follow_ups[:3])))
    step.done(
        detail=f"cites {len(cited) or len(sources)} of {len(sources)} sources",
        count=len(sources),
    )
    return {
        "answer": text.text,
        "sources": [s.model_dump(by_alias=True) for s in sources],
        "llm_calls": state.get("llm_calls", 0) + 1,
    }


async def present_draft(state: TurnState, config: RunnableConfig) -> dict[str, Any]:
    deps = deps_of(config)
    write = writer()
    draft = state.get("draft") or {}
    write(
        ui(
            c.TicketDraftUi(
                component="ticket_draft",
                run_id=run_id_of(config),
                short_description=draft["short_description"],
                description=draft.get("description"),
                urgency=draft.get("urgency", "normal"),
                caller=deps.caller.person,
                system=deps.tickets.system,
            )
        )
    )
    TextStream(write).say(
        "I've drafted a ticket. Check the details and confirm, and I'll open it."
    )
    return {}


async def confirm(state: TurnState, config: RunnableConfig) -> dict[str, Any]:
    deps = deps_of(config)
    draft = state.get("draft") or {}
    # The run stops here until the person decides; nothing before this line
    # may have side effects, because the node reruns from its start.
    decision = interrupt({"run_id": run_id_of(config), "draft": draft})
    write = writer()
    text = TextStream(write)
    if (deps.caller.kind, deps.caller.owner_key) != (
        draft.get("caller_kind"),
        draft.get("owner"),
    ):
        text.say("This draft was made in another session, so I didn't open it.")
        return {"ticket": None}
    if decision.get("action") != "confirm":
        text.say("Okay, I discarded the draft. No ticket was opened.")
        return {"ticket": None}
    short = (
        str(decision.get("short_description") or draft["short_description"]).strip()[
            :160
        ]
        or "Support request"
    )
    description = decision.get("description")
    description = (
        str(description).strip()[:4000]
        if description is not None
        else draft.get("description")
    )
    urgency = (
        decision.get("urgency")
        if decision.get("urgency") in ("low", "normal", "high")
        else draft.get("urgency", "normal")
    )
    call_id = f"create-{run_id_of(config)[:8]}"
    write(
        c.ToolCallStartEvent(
            type="TOOL_CALL_START", tool_call_id=call_id, tool_call_name="create_ticket"
        )
    )
    step = Step(write, "tool", "Opening the ticket")
    ticket = await deps.tickets.create(deps.caller, short, description or None, urgency)
    step.done(detail=ticket.number, count=1)
    write(c.ToolCallEndEvent(type="TOOL_CALL_END", tool_call_id=call_id))
    write(ui(c.TicketCreatedUi(component="ticket_created", ticket=ticket)))
    where = (
        "ServiceNow"
        if deps.tickets.system == "servicenow"
        else "the service desk queue"
    )
    text.say(
        f"Ticket {ticket.number} is open in {where}. Quote the number if you contact the service desk."
    )
    return {"ticket": ticket.model_dump(mode="json", by_alias=True)}


# --- Wiring ------------------------------------------------------------------------


def _with_step(name: str, fn):
    async def node(state: TurnState, config: RunnableConfig):
        write = writer()
        write(c.StepStartedEvent(type="STEP_STARTED", step_name=name))
        try:
            return await fn(state, config)
        finally:
            write(c.StepFinishedEvent(type="STEP_FINISHED", step_name=name))

    node.__name__ = name
    return node


def build(checkpointer=None):
    graph = StateGraph(TurnState)
    for name, fn in [
        ("route", route),
        ("act", act),
        ("rewrite", rewrite),
        ("retrieve", retrieve),
        ("grade", grade),
        ("refine", refine),
        ("answer", answer),
        ("present_draft", present_draft),
        ("confirm", confirm),
    ]:
        graph.add_node(name, _with_step(name, fn))
    graph.add_conditional_edges(
        START,
        lambda s: "route" if s.get("mode") == "chat" else "rewrite",
        ["route", "rewrite"],
    )
    graph.add_conditional_edges(
        "route", lambda s: "act" if s.get("tool_calls") else END, ["act", END]
    )
    graph.add_conditional_edges(
        "act",
        lambda s: (
            "rewrite"
            if s.get("query")
            else ("present_draft" if s.get("draft") else END)
        ),
        ["rewrite", "present_draft", END],
    )
    graph.add_edge("rewrite", "retrieve")
    graph.add_edge("retrieve", "grade")
    graph.add_conditional_edges("grade", after_grade, ["refine", "answer"])
    graph.add_edge("refine", "retrieve")
    graph.add_conditional_edges(
        "answer",
        lambda s: "present_draft" if s.get("draft") else END,
        ["present_draft", END],
    )
    graph.add_edge("present_draft", "confirm")
    graph.add_edge("confirm", END)
    return graph.compile(checkpointer=checkpointer)
