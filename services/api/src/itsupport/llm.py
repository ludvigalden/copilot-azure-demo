"""The chat model: Azure OpenAI, or the deterministic Development stand-in.

ADR 0003: ``OpenAI__Endpoint`` selects ``AzureChatOpenAI`` against the
configured deployment, authenticated with an Entra token from the managed
identity (no key). Without it, in Development only, ``StandInChatModel``
answers. The stand-in is a real LangChain chat model: it streams, it
returns tool calls when tools are bound, and it answers the rewrite and
grade calls with JSON, so the graph, the tools, the streaming and the
interface components all run exactly as they do against Azure. It reads
the ``TASK:`` line each system prompt starts with and applies plain rules;
it never claims to be a language model in what it writes.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from collections.abc import AsyncIterator, Iterator, Sequence
from typing import Any

from langchain_core.callbacks import (
    AsyncCallbackManagerForLLMRun,
    CallbackManagerForLLMRun,
)
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool

from . import tickets
from .intents import (
    GREETINGS,
    PROFILE_TRIGGERS,
    TICKET_TRIGGERS,
    without_ticket_trigger,
)
from .knowledge import terms

OPENAI_API_VERSION = "2024-10-21"


def azure_chat_model(endpoint: str, deployment: str) -> BaseChatModel:
    from azure.identity import DefaultAzureCredential, get_bearer_token_provider
    from langchain_openai import AzureChatOpenAI

    token_provider = get_bearer_token_provider(
        DefaultAzureCredential(), "https://cognitiveservices.azure.com/.default"
    )
    return AzureChatOpenAI(
        azure_endpoint=endpoint,
        azure_deployment=deployment,
        api_version=OPENAI_API_VERSION,
        azure_ad_token_provider=token_provider,
        temperature=0,
        max_retries=2,
        timeout=60,
    )


# --- The stand-in's rules -------------------------------------------------

LIST_TRIGGERS = (
    "my tickets",
    "my open tickets",
    "tickets i",
    "ticket status",
    "status of my ticket",
    "what tickets",
    "which tickets",
    "open tickets",
)
STATUS_TRIGGERS = (
    " down",
    "outage",
    "service status",
    "service health",
    "is there an issue with",
)
SERVICES = {
    "outlook": "Outlook and email",
    "email": "Outlook and email",
    "mail": "Outlook and email",
    "teams": "Microsoft Teams",
    "vpn": "VPN",
    "sharepoint": "SharePoint and intranet",
    "intranet": "SharePoint and intranet",
    "wi-fi": "Office Wi-Fi",
    "wifi": "Office Wi-Fi",
    "print": "Printing",
}
URGENT = (
    "urgent",
    "asap",
    "can't work",
    "cannot work",
    "blocked",
    "right now",
    "immediately",
)
TICKET_NUMBER = re.compile(rf"\b{tickets.NUMBER}\b", re.IGNORECASE)

# Vocabulary an IT article uses for what people type.
SYNONYMS = {
    "2fa": "multi-factor authentication",
    "mfa": "multi-factor authentication",
    "authenticator": "multi-factor authentication authenticator app",
    "pw": "password",
    "pwd": "password",
    "forgot": "reset forgotten password",
    "locked": "account locked",
    "wifi": "wi-fi wireless network",
    "internet": "wi-fi network",
    "printer": "printer print queue",
    "laptop": "laptop hardware",
    "computer": "laptop",
    "pc": "laptop",
    "slow": "slow performance",
    "phishing": "suspicious email phishing report",
    "scam": "suspicious email phishing",
    "spam": "suspicious email",
    "vpn": "vpn tunnel",
    "teams": "microsoft teams",
    "onedrive": "onedrive files sync",
    "files": "onedrive files",
    "storage": "onedrive storage",
    "software": "software install company portal",
    "app": "application company portal",
    "install": "install company portal",
    "monitor": "monitor display dock",
    "screen": "display monitor",
    "headset": "headset audio",
    "audio": "headset microphone audio",
    "mic": "microphone audio",
    "camera": "camera video",
    "phone": "mobile phone device",
    "mobile": "mobile phone device",
    "encrypt": "encryption bitlocker",
    "bitlocker": "encryption recovery key",
    "lost": "lost stolen device",
    "stolen": "lost stolen device",
    "guest": "guest wi-fi visitor",
    "visitor": "visitor guest",
    "leaving": "offboarding leaving",
    "starting": "onboarding new starter",
    "access": "access request permission",
    "share": "shared mailbox access",
}


def _last_human(messages: Sequence[BaseMessage]) -> str:
    for message in reversed(messages):
        if message.type == "human":
            return str(message.content)
    return ""


def _task(messages: Sequence[BaseMessage]) -> str:
    if messages and messages[0].type == "system":
        first = str(messages[0].content).split("\n", 1)[0]
        if first.startswith("TASK:"):
            return first.removeprefix("TASK:").strip()
    return ""


def ticket_summary(text: str) -> str:
    rest = without_ticket_trigger(text)
    if rest is None:
        return text.strip()
    summary = rest.strip(" .:-")
    for lead in (
        "please ",
        "can you ",
        "could you ",
        "i want to ",
        "i need to ",
        "for ",
    ):
        if summary.lower().startswith(lead):
            summary = summary[len(lead) :]
    return summary[:1].upper() + summary[1:] if summary else ""


HELLO = (
    "Hi! Ask me an IT how-to question, ask about your tickets or your profile, "
    "or ask me to open a ticket."
)
CAPABILITIES = (
    "I answer IT questions from the knowledge base with sources, show your profile "
    "and tickets, check service status, and draft tickets for you to confirm."
)


def route(text: str) -> tuple[str, list[dict[str, Any]]]:
    """Text reply or tool calls for one message (the stand-in's router)."""
    lowered = text.strip().lower().rstrip("?!.")
    if (
        lowered in GREETINGS
        or lowered.startswith(("hi ", "hello "))
        and len(lowered) < 20
    ):
        return (HELLO, [])
    if "what can you do" in lowered or lowered in {"help", "/help"}:
        return (CAPABILITIES, [])
    calls: list[dict[str, Any]] = []
    if any(t in lowered for t in TICKET_TRIGGERS):
        summary = ticket_summary(text) or "Support request"
        urgency = "high" if any(u in lowered for u in URGENT) else "normal"
        calls.append(
            {
                "name": "draft_ticket",
                "args": {
                    "short_description": summary[:160],
                    "description": text.strip(),
                    "urgency": urgency,
                },
            }
        )
        return "", calls
    number = TICKET_NUMBER.search(text)
    if number:
        calls.append(
            {"name": "get_ticket", "args": {"number": number.group(0).upper()}}
        )
    elif any(t in lowered for t in LIST_TRIGGERS):
        calls.append({"name": "list_my_tickets", "args": {}})
    if any(t in lowered for t in PROFILE_TRIGGERS):
        calls.append({"name": "get_my_profile", "args": {}})
    if any(t in f" {lowered}" for t in STATUS_TRIGGERS):
        named = sorted({label for key, label in SERVICES.items() if key in lowered})
        calls.append({"name": "check_service_status", "args": {"services": named}})
    if not calls:
        calls.append({"name": "search_knowledge_base", "args": {"query": text.strip()}})
    return "", calls


def rewrite(question: str) -> dict[str, list[str]]:
    words = terms(question)
    keywords = " ".join(words)
    expanded = " ".join(
        dict.fromkeys(
            word
            for token in re.findall(r"[a-z0-9\-]+", question.lower())
            for word in SYNONYMS.get(token, "").split()
        )
    )
    queries = [question.strip()]
    for candidate in (keywords, f"{keywords} {expanded}".strip()):
        if candidate and candidate not in queries:
            queries.append(candidate)
    return {"queries": queries[:3]}


_PASSAGE = re.compile(
    r"^\[(?P<id>[^\]]+)\] (?P<title>.*?) — (?P<section>.*)$", re.MULTILINE
)


def _passages(prompt: str) -> list[dict[str, str]]:
    """Parse the grade/answer prompts' passage blocks back into fields."""
    out = []
    blocks = re.split(r"\n(?=\[)", prompt)
    for block in blocks:
        head, _, body = block.partition("\n")
        match = _PASSAGE.match(head)
        if match:
            out.append({**match.groupdict(), "text": body.strip()})
    return out


def grade(prompt: str) -> dict[str, Any]:
    question = prompt.split("QUESTION:", 1)[-1].split("\n", 1)[0].strip()
    wanted = set(terms(question))
    how_to = bool(re.match(r"(how|where|what steps)\b", question.lower()))
    expanded = set(
        terms(
            " ".join(
                SYNONYMS.get(w, "")
                for w in re.findall(r"[a-z0-9\-]+", question.lower())
            )
        )
    )
    relevant: list[tuple[float, str]] = []
    passages = _passages(prompt.split("PASSAGES:", 1)[-1])
    for rank, passage in enumerate(passages):
        have = set(terms(f"{passage['title']} {passage['section']} {passage['text']}"))
        if not wanted:
            break
        overlap = len(wanted & have) / len(wanted)
        bonus = 0.15 if expanded & have else 0.0
        # Among one article's sections, the one whose heading names what was
        # asked, or that holds the steps a how-to question asks for, wins.
        heading = set(terms(passage["section"])) - set(terms(passage["title"]))
        if wanted & heading:
            bonus += 0.2
        titled = wanted & set(terms(passage["title"]))
        if (
            how_to
            and titled
            and re.search(r"^\s*\d+\.\s", passage["text"], re.MULTILINE)
        ):
            bonus += 0.2
        if overlap + bonus >= 0.5 or (rank == 0 and overlap + bonus >= 0.34):
            relevant.append((overlap + bonus - rank * 0.01, passage["id"]))
    relevant.sort(reverse=True)
    ids = [pid for _, pid in relevant]
    sufficient = bool(ids)
    refined = ""
    if not sufficient:
        refined = " ".join(dict.fromkeys([*sorted(wanted), *sorted(expanded)]))
    follow_ups = []
    titles = {p["id"]: p for p in passages}
    used = {titles[i]["title"] for i in ids if i in titles}
    for passage in passages:
        if passage["id"] in ids or passage["title"] not in used:
            continue
        follow_ups.append(f"{passage['title']}: {passage['section']}")
    # Then related articles the search also found, by their titles.
    for passage in passages:
        if passage["title"] not in used and passage["title"] not in follow_ups:
            follow_ups.append(passage["title"])
    # Nothing related was found: offer what the assistant can do next.
    if sufficient and not follow_ups:
        follow_ups = ["Open a ticket", "Show my tickets"]
    return {
        "relevant": ids,
        "sufficient": sufficient,
        "refined_query": refined,
        "follow_ups": follow_ups[:2],
    }


def _sentences(text: str) -> list[str]:
    """Prose sentences and whole list items, Markdown emphasis removed."""
    units: list[str] = []
    prose: list[str] = []
    item: list[str] | None = None

    def flush_item() -> None:
        nonlocal item
        if item:
            units.append(" ".join(item))
        item = None

    for raw in text.splitlines():
        line = raw.strip()
        marker = re.match(r"^(?:\d+\.|[-*])\s+(.*)$", line)
        if marker:
            flush_item()
            item = [marker.group(1)]
        elif item is not None and raw.startswith(" ") and line:
            item.append(line)
        else:
            flush_item()
            if line:
                prose.append(line)
    flush_item()
    flat = " ".join(prose)
    units = [*re.split(r"(?<=[.!?])\s+", flat), *units] if flat else units
    return [re.sub(r"[*_`]", "", unit).strip() for unit in units if unit.strip()]


def answer(prompt: str) -> str:
    """An extractive answer: the sentences that best match the question."""
    sources, _, tail = prompt.split("SOURCES:", 1)[-1].partition("\nQUESTION:")
    passages = _passages(sources)
    if not passages:
        return (
            "The knowledge base has no article that answers this. "
            "I can open a ticket so the service desk can help."
        )
    wanted = set(terms(tail.strip().split("\n", 1)[0]))
    scored = []
    for number, passage in enumerate(passages[:3], start=1):
        for index, sentence in enumerate(_sentences(passage["text"])):
            overlap = len(wanted & set(terms(sentence)))
            score = overlap - 0.05 * index - 0.4 * (number - 1)
            scored.append((score, number, index, sentence))
    best = sorted(
        (entry for entry in scored if entry[0] > 0), key=lambda e: e[0], reverse=True
    )[:2]
    if not best:
        best = [entry for entry in scored if entry[1] == 1][:2]
    best.sort(key=lambda e: (e[1], e[2]))
    parts = [f"{sentence.rstrip('.')}. [{number}]" for _, number, _, sentence in best]
    if re.search(r"^\s*\d+\.\s", passages[0]["text"], re.MULTILINE):
        parts.append(f"The steps from “{passages[0]['section']}” are listed below [1].")
    return " ".join(parts)


class StandInChatModel(BaseChatModel):
    """Deterministic, rule-based chat model for Development and the tests."""

    stream_delay: float = 0.0

    @property
    def _llm_type(self) -> str:
        return "itsupport-stand-in"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any):
        return self.bind(
            tools=[convert_to_openai_tool(tool) for tool in tools], **kwargs
        )

    def _respond(
        self, messages: Sequence[BaseMessage], tools: list | None
    ) -> AIMessage:
        task = _task(messages)
        prompt = str(messages[-1].content) if messages else ""
        if task == "route" and tools:
            text, calls = route(_last_human(messages))
            return AIMessage(
                content=text,
                tool_calls=[
                    {**call, "id": f"call_{uuid.uuid4().hex[:12]}", "type": "tool_call"}
                    for call in calls
                ],
            )
        if task == "rewrite":
            question = prompt.split("QUESTION:", 1)[-1].strip()
            return AIMessage(content=json.dumps(rewrite(question)))
        if task == "grade":
            return AIMessage(content=json.dumps(grade(prompt)))
        if task == "answer":
            return AIMessage(content=answer(prompt))
        return AIMessage(
            content="I can help with IT questions, tickets and your profile."
        )

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        message = self._respond(messages, kwargs.get("tools"))
        return ChatResult(generations=[ChatGeneration(message=message)])

    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        message = self._respond(messages, kwargs.get("tools"))
        yield from self._chunks(message)

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        message = self._respond(messages, kwargs.get("tools"))
        for chunk in self._chunks(message):
            if self.stream_delay:
                await asyncio.sleep(self.stream_delay)
            yield chunk

    @staticmethod
    def _chunks(message: AIMessage) -> Iterator[ChatGenerationChunk]:
        text = str(message.content)
        pieces = re.findall(r"\S+\s*|\s+", text) if text else []
        for piece in pieces:
            yield ChatGenerationChunk(message=AIMessageChunk(content=piece))
        if message.tool_calls:
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "name": call["name"],
                            "args": json.dumps(call["args"]),
                            "id": call["id"],
                            "index": index,
                            "type": "tool_call_chunk",
                        }
                        for index, call in enumerate(message.tool_calls)
                    ],
                )
            )
        if not pieces and not message.tool_calls:
            yield ChatGenerationChunk(message=AIMessageChunk(content=""))
