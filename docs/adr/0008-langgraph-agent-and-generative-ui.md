# 0008 - A LangGraph agent in Python, with typed generative UI

- **Status:** Accepted
- **Date:** 2026-12-12

This record covers three linked decisions: the API's language and
agent framework, how the agent's work reaches the interface, and the
bounds that keep a question's cost predictable. It amends ADRs 0002,
0003, 0004 and 0005 where they named the C# API; their amendments
point here.

## Context

The assistant answered a question with one retrieval and one model
call. The answer was a paragraph with a list of article titles, and
escalation was a button that opened a ticket from the question as
written. That shape could not show its work, could not ask before
acting, and retrieved poorly whenever a question's words differed from
an article's (searching "2FA on a new phone" did not find "Move
multi-factor authentication to a new phone").

The rebuild needed an agent with a few honest tools (knowledge search,
the caller's profile and manager, their tickets, ticket creation with
a confirmation step), retrieval that rewrites and grades, and an
interface that shows the steps, the passages it cites, and forms where
a person decides. It also had to keep what the system already
guarantees: Entra sign-in with a guest mode, the Graph on-behalf-of
call with the managed identity's assertion and no secret, Table
Storage or ServiceNow tickets, the Bot Framework endpoint, the
contract-first drift gate and connector generation, the stand-ins of
ADR 0003, one container image, and no new always-on Azure resource.

## Decision: Python, FastAPI and LangGraph

The API is a Python 3.13 service on FastAPI, and the chat turn is a
LangGraph `StateGraph`. The graph does the following:

1. Routes the message: a tool call, a knowledge question or a direct
   reply.
2. Rewrites a knowledge question into up to three search queries.
3. Searches each query hybrid, keyword plus vector, and fuses the
   lists with reciprocal rank fusion. On Azure AI Search the semantic
   ranker reranks the primary query; locally a lexical reranker stands
   in.
4. Grades the passages and refines the query once if they do not
   answer it.
5. Answers, citing passages by number.

Ticket creation interrupts the graph (`interrupt`). The draft goes to
the person as a form, and their decision resumes the run
(`Command(resume=...)`) from an in-memory checkpoint.

The case for Python over extending the C# service:

- **The agent framework.** LangGraph's Python library is the
  reference implementation. Interrupt and resume, checkpoints, the
  custom stream writer and tool binding are first-class there.
  Building the same thing in .NET meant Semantic Kernel's agent
  framework, whose human-in-the-loop and streaming-graph pieces were
  less settled, or a hand-built state machine.
- **One language for the AI work.** The ingester and the evaluation
  gate were already Python. Chunking now has one implementation that
  the API's local search imports the same way (a test pins the two
  together), and the evaluation reads the answer prompt and its token
  cap straight from the agent's module.
- **Nothing was lost on the platform side.** The Microsoft 365 Agents
  SDK has a Python host (`microsoft-agents-hosting-fastapi`), MSAL
  covers on-behalf-of with a managed-identity assertion, and the Azure
  SDKs for Search and Tables have async clients.

The cost is a rewrite: the C# controllers, bot classes and their tests
were removed rather than kept beside the new service. Every behavior
they tested has a Python test (`services/api/tests`). One image still
serves the SPA and the API.

## Decision: typed components over an AG-UI event stream

`POST /api/chat` streams server-sent events in the AG-UI event
vocabulary:

- run, step, text-message and tool-call events;
- two `CUSTOM` events: `activity`, one visible step with its count and
  timing, and `ui`, one interface component.

The components are a closed, typed set in the OpenAPI document:

- sources, with passage-level citations;
- a checklist quoted verbatim from a cited passage's numbered list;
- a ticket draft form, a created ticket, a ticket table;
- a profile card, service status, follow-up questions.

Tools and graph nodes emit them; the model never writes interface
code or markup. The SPA renders each with Fluent UI, so the components
share the app's tokens, dark theme, focus handling and feed semantics
(ADR 0007).

We evaluated six options for generative UI:

| Option | What it is | Why not adopted |
|---|---|---|
| OpenUI (Thesys) | An open specification where the model writes UI in a compact language that a React renderer turns into components | The model authors the interface, so what renders depends on generation, not on code we review. Its LangGraph integration is in the JS SDK, while our graph is Python. The renderer and component library add to a bundle that is already large. It makes no accessibility claims we could hold it to. |
| CopilotKit with AG-UI | A React framework on the AG-UI protocol, with LangGraph (Python) support, tool-rendered UI and human-in-the-loop hooks | Closest fit, and the event vocabulary is adopted from it. The full framework adds its runtime layer and its own chat components and styling beside Fluent. The few hooks we need are a small reducer (`apps/web/src/chat/conversation.ts`). A CopilotKit client can later be pointed at the same stream. |
| assistant-ui | Headless React chat primitives with tool UIs and a LangGraph adapter | Its adapter targets the LangGraph Platform API, and its styled layer is Tailwind and shadcn. That is a second design system next to Fluent, for primitives Fluent already provides. |
| LangGraph generative UI | `push_ui_message` from the graph, rendered by `LoadExternalComponent` from component bundles the LangGraph server hosts | Needs the LangGraph Platform server to host and serve the bundles. That is a new always-on service, or a license, for this deployment. |
| Vercel AI SDK | `useChat` with typed tool parts; RSC `streamUI`, whose development is paused | The UI pieces assume a TypeScript server. A Python backend can speak its data-stream protocol, but it gains nothing over the AG-UI events already defined. |
| Thesys C1 | A hosted, OpenAI-compatible API that returns UI specifications for its React SDK | Conversation data would leave Azure for a third-party model service, it is a paid always-on dependency, and the model authors the UI. |

Every option except C1 can render typed, tool-emitted components; the
difference is what each adds. The contract already defines the
events, and Fluent already renders the controls, so the remaining work
is a reducer and eight components. Those are tested with the rest of
the SPA and checked with axe in the end-to-end tests. The interface
labels the service-status component and the stand-in directory's
profile as demo data.

## Decision: bounded model calls and semantic queries

The bounds live in `services/api/src/itsupport/agent/prompts.py`, and
the tests pin them.

| Bound | Value |
|---|---|
| Model calls a chat turn | at most 5: route 1, rewrite 1, grade up to 2, answer 1. A turn that reaches the cap answers from what it has. |
| Model calls an `/api/answers` request | at most 4 (no routing step). |
| Retrieval rounds | at most 2 (the first and one refinement). |
| Semantic ranker queries | 1 a retrieval round, on the primary query only. The free tier includes 1,000 semantic queries a month; when the ranker refuses, the round falls back to hybrid fusion and says so in its step. |
| Completion tokens | route 200, rewrite 120, grade 220, answer 256; at most 1,016 a turn. |
| Passages | up to 6 new passages a round are graded (600 characters each), with the earlier round's relevant ones; 3 are cited. |
| History | the last 6 exchanges, 2,000 characters a message. |

At gpt-4.1-mini's list price for a regional Standard deployment, a
worst-case turn (about 6,000 prompt tokens and 1,016 completion
tokens) costs under 0.05 SEK. Treat that as an estimate: it assumes
about 10 SEK to the US dollar, and the price should be checked against
the subscription's invoice. The search service embeds each rewritten
query, at negligible cost. No Azure resource was added: the agent
runs in the existing container app, which still scales to zero. The
checkpoint that holds a ticket draft is in memory, so a draft does not
survive a restart. The form then offers to open the ticket directly,
through the same validated `/api/tickets` call.

The chat deployment's capacity rises from 1 to 20 and the embedding
deployment's from 1 to 10. Both bill per token, so capacity is a rate
limit, not a reservation. At capacity 1, one question could use up a
minute's requests.

## Consequences

- **Contract.** It grows by the chat stream, the ticket list and
  lookup, and the guest session. The connector generation leaves out
  the streaming operation, which a Power Platform connector cannot
  consume.
- **Guest tickets.** A guest's tickets are scoped to a per-browser
  session id (`X-Guest-Session`). Any client can invent such an id,
  so it scopes the demo's list; it does not authenticate.
- **The bot.** Its knowledge answers run the same graph path, so they
  gain the rewrite, grading and section-level citations. Its intents,
  guest semantics and Adaptive Card are unchanged (see
  [agent.md](../agent.md)).
- **Evaluation.** The golden set grows to 24 questions, and its
  budgets are derived from that count (ADR 0004 amendment).
- **Deployment.** The ingester's section headings and anchors change
  every document in the index, so the index must be refilled after
  this release.
