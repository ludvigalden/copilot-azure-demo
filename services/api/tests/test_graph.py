"""The agent graph on the stand-in model: tools, retrieval loop, caps, drafts."""

from __future__ import annotations

import json
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from pydantic import Field

from itsupport import contract as c
from itsupport.agent import prompts as p
from itsupport.agent.graph import Deps, checklist
from itsupport.agent.runner import AgentRunner
from itsupport.contract import Person
from itsupport.identity import DEV, Caller, StubDirectory, guest
from itsupport.knowledge import LocalSearcher, Passage
from itsupport.llm import StandInChatModel, _task
from itsupport.settings import REPO_ROOT
from itsupport.tickets import MemoryTicketStore

SEARCHER = LocalSearcher.from_directory(REPO_ROOT / "kb")


class ScriptedModel(StandInChatModel):
    """The stand-in, with chosen tasks answered from a script; counts calls."""

    script: dict[str, Any] = Field(default_factory=dict)
    calls: list[str] = Field(default_factory=list)

    def _respond(self, messages, tools):
        task = _task(messages)
        self.calls.append(task)
        scripted = self.script.get(task)
        if scripted is not None:
            value = scripted(messages) if callable(scripted) else scripted
            return AIMessage(
                content=json.dumps(value) if isinstance(value, dict) else str(value)
            )
        return super()._respond(messages, tools)


def deps(model=None, caller: Caller | None = None, tickets=None) -> Deps:
    return Deps(
        model=model or ScriptedModel(calls=[]),
        searcher=SEARCHER,
        tickets=tickets or MemoryTicketStore(),
        directory=StubDirectory(),
        caller=caller or Caller(kind="development", person=DEV),
    )


async def run(runner: AgentRunner, d: Deps, **request) -> list[dict]:
    body = c.ChatRequest.model_validate(request)
    return [
        event.model_dump(by_alias=True, exclude_none=True)
        async for event in runner.stream(body, d)
    ]


def ui(events, component=None):
    found = [e["value"] for e in events if e.get("name") == "ui"]
    return [v for v in found if component is None or v["component"] == component]


def activities(events, kind=None):
    done = [
        e["value"]
        for e in events
        if e.get("name") == "activity" and e["value"]["status"] == "done"
    ]
    return [a for a in done if kind is None or a["kind"] == kind]


def text(events) -> str:
    return "".join(e["delta"] for e in events if e["type"] == "TEXT_MESSAGE_CONTENT")


async def test_knowledge_turn_runs_the_whole_retrieval_pipeline():
    model = ScriptedModel(calls=[])
    events = await run(
        AgentRunner(), deps(model), message="How do I connect to the VPN?"
    )
    for event in events:
        c.ChatEvent.model_validate(event)
    assert [a["kind"] for a in activities(events)] == [
        "understand",
        "rewrite",
        "search",
        "rerank",
        "grade",
        "answer",
    ]
    assert model.calls == ["route", "rewrite", "grade", "answer"]
    rewrite = activities(events, "rewrite")[0]
    assert 1 <= len(rewrite["queries"]) <= 3
    sources = ui(events, "sources")[0]["sources"]
    assert sources[0]["url"].startswith("kb/vpn.md#")
    assert sources[0]["section"]
    assert "[1]" in text(events)
    steps = ui(events, "checklist")[0]
    assert steps["steps"][0].startswith("Open the VPN client")
    assert ui(events, "follow_ups")
    assert events[-1] == {
        **events[-1],
        "type": "RUN_FINISHED",
        "outcome": "success",
        "llmCalls": 4,
    }


async def test_text_is_streamed_in_several_deltas():
    events = await run(
        AgentRunner(), deps(), message="How do I reset a forgotten password?"
    )
    deltas = [e for e in events if e["type"] == "TEXT_MESSAGE_CONTENT"]
    assert len(deltas) > 5
    starts = [e for e in events if e["type"] == "TEXT_MESSAGE_START"]
    ends = [e for e in events if e["type"] == "TEXT_MESSAGE_END"]
    assert len(starts) == len(ends) >= 1


async def test_insufficient_passages_trigger_one_refined_search():
    graded = []

    def grade(messages):
        graded.append(messages[-1].content)
        first = len(graded) == 1
        return {
            "relevant": [] if first else ["printer-1"],
            "sufficient": not first,
            "refined_query": "add office printer" if first else "",
            "follow_ups": [],
        }

    model = ScriptedModel(calls=[], script={"grade": grade})
    events = await run(AgentRunner(), deps(model), message="thing on floor 3 broken")
    kinds = [a["kind"] for a in activities(events)]
    assert kinds.count("search") == 2
    assert "refine" in kinds
    refine = activities(events, "refine")[0]
    assert refine["queries"] == ["add office printer"]
    assert model.calls == ["route", "rewrite", "grade", "grade", "answer"]
    assert events[-1]["llmCalls"] == p.MAX_LLM_CALLS_PER_TURN


async def test_retrieval_stops_after_the_round_cap():
    never = {
        "relevant": [],
        "sufficient": False,
        "refined_query": "try again",
        "follow_ups": [],
    }
    model = ScriptedModel(calls=[], script={"grade": never})
    events = await run(AgentRunner(), deps(model), message="quantum flux capacitor")
    assert [a["kind"] for a in activities(events)].count(
        "search"
    ) == p.MAX_RETRIEVAL_ROUNDS
    assert model.calls.count("grade") == 2
    assert model.calls.count("answer") == 0  # nothing relevant: no grounded answer
    assert "couldn't find" in text(events)
    chips = ui(events, "follow_ups")[0]["suggestions"]
    assert chips == ["Open a ticket: quantum flux capacitor"]
    assert events[-1]["llmCalls"] <= p.MAX_LLM_CALLS_PER_TURN


async def test_answers_mode_skips_routing_and_cites_at_most_three():
    model = ScriptedModel(calls=[])
    result = await AgentRunner().answer("How do I add an office printer?", deps(model))
    assert model.calls == ["rewrite", "grade", "answer"]
    assert result.sources is not None
    assert 1 <= len(result.sources) <= p.MAX_SOURCES
    assert len(result.chunks) == len(result.sources)
    assert result.citations[0].url.startswith("kb/printer.md#")
    assert len({cite.url for cite in result.citations}) == len(result.citations)


async def test_answers_mode_never_exceeds_four_calls():
    never = {
        "relevant": [],
        "sufficient": False,
        "refined_query": "again",
        "follow_ups": [],
    }
    model = ScriptedModel(calls=[], script={"grade": never})
    result = await AgentRunner().answer("unrelated words entirely", deps(model))
    assert len(model.calls) <= p.MAX_LLM_CALLS_PER_TURN - 1
    assert result.citations  # the evaluation path cites what it consulted


async def test_greeting_answers_without_tools_or_search():
    model = ScriptedModel(calls=[])
    events = await run(AgentRunner(), deps(model), message="hello")
    assert model.calls == ["route"]
    assert text(events).startswith("Hi")
    assert not activities(events, "search")


async def test_profile_and_tickets_tools_render_components():
    tickets = MemoryTicketStore()
    caller = Caller(kind="development", person=DEV)
    await tickets.create(caller, "Docking station broken", None, "normal")
    events = await run(
        AgentRunner(), deps(tickets=tickets), message="show my profile and my tickets"
    )
    table = ui(events, "ticket_table")[0]
    assert [t["shortDescription"] for t in table["tickets"]] == [
        "Docking station broken"
    ]
    card = ui(events, "profile_card")[0]
    assert card["profile"]["displayName"] == "Dev User"
    assert card["origin"] == "development"
    assert events[-1]["llmCalls"] == 1
    names = [e["toolCallName"] for e in events if e["type"] == "TOOL_CALL_START"]
    assert names == ["list_my_tickets", "get_my_profile"]


async def test_service_status_is_labelled_demo_data():
    events = await run(AgentRunner(), deps(), message="is teams down?")
    status = ui(events, "service_status")[0]
    assert status["demoData"] is True
    assert [s["service"] for s in status["services"]] == ["Microsoft Teams"]


async def test_get_ticket_only_finds_the_callers_own():
    tickets = MemoryTicketStore()
    other = Caller(kind="user", person=Person(display_name="O", email="o@x.com"))
    theirs = await tickets.create(other, "Not yours", None, "normal")
    events = await run(
        AgentRunner(), deps(tickets=tickets), message=f"status of {theirs.number}?"
    )
    assert not ui(events, "ticket_table")
    assert "can't find a ticket" in text(events)


async def test_draft_interrupts_then_confirm_creates_the_ticket():
    runner, tickets = AgentRunner(), MemoryTicketStore()
    caller = guest("session-abcd-1234")
    d = deps(tickets=tickets, caller=caller)
    events = await run(runner, d, message="please open a ticket: my laptop won't boot")
    draft = ui(events, "ticket_draft")[0]
    assert draft["shortDescription"] == "My laptop won't boot"
    assert draft["caller"]["displayName"] == "Guest"
    assert events[-1]["outcome"] == "interrupt"
    assert tickets.rows == []  # nothing is created before the person confirms

    resumed = await run(
        runner,
        d,
        resume={
            "runId": draft["runId"],
            "action": "confirm",
            "shortDescription": "Laptop does not boot",
            "urgency": "high",
        },
    )
    created = ui(resumed, "ticket_created")[0]["ticket"]
    assert created["shortDescription"] == "Laptop does not boot"
    assert created["urgency"] == "high"
    assert resumed[-1]["outcome"] == "success"
    assert [t.number for t in await tickets.list(caller)] == [created["number"]]

    again = await run(
        runner,
        d,
        resume={"runId": draft["runId"], "action": "confirm", "shortDescription": "x"},
    )
    assert again[-1] == {**again[-1], "type": "RUN_ERROR", "code": "draft_expired"}
    assert len(tickets.rows) == 1


async def test_cancel_discards_the_draft():
    runner, tickets = AgentRunner(), MemoryTicketStore()
    d = deps(tickets=tickets)
    events = await run(runner, d, message="open a ticket, urgent: printer on fire")
    draft = ui(events, "ticket_draft")[0]
    assert draft["urgency"] == "high"
    resumed = await run(
        runner,
        d,
        resume={"runId": draft["runId"], "action": "cancel", "shortDescription": "x"},
    )
    assert "discarded" in text(resumed)
    assert tickets.rows == []


async def test_a_draft_cannot_be_confirmed_by_another_caller():
    runner, tickets = AgentRunner(), MemoryTicketStore()
    events = await run(
        runner,
        deps(tickets=tickets, caller=guest("session-aaaa-1111")),
        message="open a ticket: VPN broken",
    )
    run_id = ui(events, "ticket_draft")[0]["runId"]
    resumed = await run(
        runner,
        deps(tickets=tickets, caller=guest("session-bbbb-2222")),
        resume={"runId": run_id, "action": "confirm", "shortDescription": "VPN broken"},
    )
    assert "another session" in text(resumed)
    assert tickets.rows == []


async def test_unknown_run_is_expired():
    events = await run(
        AgentRunner(),
        deps(),
        resume={"runId": "run-unknown", "action": "confirm", "shortDescription": "x"},
    )
    assert [e["type"] for e in events] == ["RUN_STARTED", "RUN_ERROR"]


async def test_model_failure_ends_the_run_with_an_error_event():
    def broken(_messages):
        raise RuntimeError("boom")

    model = ScriptedModel(calls=[], script={"rewrite": broken})
    events = await run(
        AgentRunner(), deps(model), message="How do I connect to the VPN?"
    )
    assert events[-1]["type"] == "RUN_ERROR"
    assert events[-1]["code"] == "failed"
    assert "boom" not in events[-1]["message"]


async def test_history_reaches_the_rewrite():
    seen = []

    def rewrite(messages):
        seen.append(messages[-1].content)
        return {"queries": ["vpn certificate expired"]}

    model = ScriptedModel(calls=[], script={"rewrite": rewrite})
    await run(
        AgentRunner(),
        deps(model),
        message="and if it says the certificate expired?",
        history=[
            {"role": "user", "text": "How do I connect to the VPN?"},
            {"role": "assistant", "text": "Open the VPN client..."},
        ],
    )
    assert "How do I connect to the VPN?" in seen[0]


def test_checklist_reads_the_numbered_list_verbatim():
    passage = Passage(
        id="x-1",
        title="T",
        section="Connect",
        text="Intro.\n\n1. Open the *client*.\n2. Select the profile\n   and connect.\n\nAfter.",
        url="kb/x.md#connect",
    )
    assert checklist(passage) == ["Open the client.", "Select the profile and connect."]


def test_prompts_state_the_caps():
    assert p.MAX_ANSWER_TOKENS == 256
    assert p.MAX_LLM_CALLS_PER_TURN == 5
    for prompt in (p.ROUTE_PROMPT, p.REWRITE_PROMPT, p.GRADE_PROMPT, p.ANSWER_PROMPT):
        assert prompt.startswith("TASK: ")


@pytest.mark.parametrize(
    ("message", "tool"),
    [
        ("I need to raise a ticket about my monitor", "draft_ticket"),
        ("what tickets do I have open", "list_my_tickets"),
        ("who is my manager", "get_my_profile"),
        ("is outlook down", "check_service_status"),
    ],
)
async def test_stand_in_routes_messages_to_tools(message, tool):
    events = await run(AgentRunner(), deps(), message=message)
    names = [e["toolCallName"] for e in events if e["type"] == "TOOL_CALL_START"]
    assert names and names[0] == tool


async def test_how_to_questions_go_through_retrieval_not_a_tool_event():
    events = await run(AgentRunner(), deps(), message="my laptop is slow")
    assert not [e for e in events if e["type"] == "TOOL_CALL_START"]
    assert activities(events, "search")
    assert ui(events, "sources")[0]["sources"][0]["url"].startswith("kb/slow-laptop.md")
