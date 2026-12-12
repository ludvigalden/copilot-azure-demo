# The conversational agent

The web app is not the only way to talk to the assistant. The same API
service also hosts a conversational agent: a bot that answers the same
questions from the same knowledge base and opens tickets in the same
store, over any Bot Framework channel. The web SPA posts to `/api/*`;
the agent receives Bot Protocol activities at `/api/bot/messages`. One
service, one retrieval pipeline, one ticket store, two doors in.

This page describes the agent as it exists today. The earlier Power
Platform agent design is the banked secondary path:
[copilot-studio-agent.md](copilot-studio-agent.md) records
its design and [power-platform-setup.md](power-platform-setup.md)
its setup checklist.

## What the agent can do

Routing is plain pattern dispatch — no generative orchestration — so
every branch is unit-testable and reads top to bottom in
`services/api/src/itsupport/bot.py`, hosted on the Microsoft 365
Agents SDK for Python in the same FastAPI application as the API:

- **Answer a how-to question.** The question runs the same knowledge
  path of the agent graph the web chat uses (ADR 0008): rewritten
  queries, hybrid search, grading and at most one refinement. The
  reply carries the same citations; the agent renders them as a
  `Sources:` block of numbered references with section links. The bot
  does not stream: the channel receives the finished answer.
- **Escalate into a ticket.** A message starting with `escalate:` (or
  another ticket phrase, such as "open a ticket") creates a ticket through the normal ticket service — Table Storage
  by default, ServiceNow when credentials are configured — and
  replies with an Adaptive Card carrying the `IT-<date>-<suffix>`
  number the caller references afterwards. The ticket records the
  guest caller: the sender fields a channel asserts (name, email,
  object id) are client-controllable and are not verified Entra
  claims, so nothing derived from them is stored until Teams single
  sign-on supplies a verified user token.
- **Look up a profile.** Directory lookup needs a verified user
  token, and a verified delegated sign-on flow is not wired for the
  bot; the sender a channel asserts is not one. Until such a flow is
  wired, the intent says so and points at the web app instead. Only a
  Development run, where the stand-in directory answers, shows a
  profile.

The web chat asks the person to confirm a ticket draft before it
creates anything; the bot keeps its direct `escalate:` behavior, since
the message itself is the explicit request and the caller is always
the guest.

Around the three intents sit the small system behaviors: a greeting
when the bot joins a conversation, an explicit reset, a fallback that
states what the agent can do, and error handling. Development runs
accept unsigned local activity posts, which is how the headless
development loop drives every intent over plain HTTP; production
requires the bot's JWT authentication scheme on the endpoint.

## Identity: the bot is the managed identity

The Azure Bot registration's Microsoft App identity is the
application's user-assigned managed identity — the bot's app ID is
that identity's client ID, and the registration points at the identity
resource. Channel traffic into the app therefore authenticates with
the same identity the API already uses outbound, and no client secret
exists anywhere. Terraform owns the registration and its channels; see
ADR 0005 for the decision and ADR 0004 for the infrastructure around
it.

## Hardening posture

Two deliberate postures in the request path, stated as they stand:

- **No allowed-callers list.** The Python SDK's JWT middleware
  (`microsoft-agents-hosting-fastapi` 1.10) validates a Bot Framework
  or Entra token whose audience is the bot's client ID (a GUID, the
  managed identity's) and keeps no caller list of its own, so any
  caller holding such a token is accepted. In production a request
  without a token gets 401; only Development accepts unsigned posts. How a caller would acquire such a
  token depends on the scopes the bot's app registration exposes and
  is not verified live. Populating the caller list is optional
  hardening and a user decision; the `*` wildcard is never set, and
  the Azure Bot Service-only mode is wrong for this architecture.
- **Forwarded headers trust one hop.** The rate limiter reads only
  the rightmost `X-Forwarded-For` entry, the one the Container Apps
  ingress appends, and uvicorn's proxy-header handling is off, so a
  client-supplied entry cannot choose the address the limiter
  partitions on. The residual: an
  in-environment peer with direct reach to the container port would
  be trusted as the ingress. No live multi-IP proof of this posture
  exists.

## Channels

The registration carries three channels:

- **Direct Line** — a signed REST surface for headless clients. This
  is the channel scripted verification uses, and the one tooling
  should use.
- **Web Chat** — the token service that a web chat client would
  exchange a secret with. No client embeds it today.
- **Microsoft Teams** — the channel is live on the bot, and the
  installable Teams app package is built by
  `scripts/build-teams-package.sh` from `apps/teams/manifest.json`.
  The tenant this demo runs in carries no Teams service: publishing
  the package there is blocked upstream of this repository, and the
  publish script (`scripts/publish-teams-app.sh`) is ready for a
  tenant that has the service. Nothing else waits on it.

Staging runs the same registration for its own bot under the staging
prefix; only the owner apply declares the Teams channel, since Teams
is one tenant-wide service rather than a per-environment resource.

## Proving the agent end to end, headlessly

`scripts/verify-bot-conversation.sh` holds a real conversation over
Direct Line and asserts the knowledge answer carries a citation — the
same assertion a Teams or Web Chat conversation would show, scripted
so it runs anywhere an `az login` with the channel-key read permission
does:

```sh
az login                      # a principal that can read the channel keys
scripts/verify-bot-conversation.sh
```

The script fetches the Direct Line key for the bot, opens a
conversation, sends a warm-up message (the container app scales to
zero, and the first delivery after an idle period can outlive the
connector's patience while the app cold-starts), then asks a knowledge
question and passes only if the reply cites its sources. The question,
bot name, and resource group are environment-variable overridable.
