# IT Support Assistant

Copyright (c) 2026 Ludvig Aldén. All rights reserved; see [LICENSE](LICENSE).

A working demo of an IT-support assistant: a LangGraph agent in a
Python API, a React chat interface, and Microsoft Entra ID. Ask it a
question and it rewrites it into search queries, searches a knowledge
base of Markdown articles (hybrid keyword and vector search with the
semantic ranker), checks that the passages answer the question, and
streams an answer that cites the passages it used. Each step it took
is shown with its counts and timings. Signed in on the web, it can
look up your profile and manager in Microsoft Graph. It drafts support
tickets for you to confirm, in a built-in Table Storage store or in
ServiceNow when ServiceNow credentials are configured, and lists the
tickets you opened. The web app is one of two
doors in: the same API also hosts a conversational agent that any Bot
Framework channel can reach — Direct Line for headless clients, with
the Microsoft Teams channel live and the installable app package ready
to publish once the tenant carries Teams. Bot callers are recorded as
guests until single sign-on verifies them
([docs/agent.md](docs/agent.md)).

The deployed demo runs at <https://copilot-azure.demo.ludvigalden.com>.
Signing in requires an account in the demo's Microsoft Entra tenant;
everyone else can continue as a guest.

The repository is deliberately small and readable end to end. Every
technology it uses does a real job:

| Technology | Role |
|---|---|
| TypeScript (React, Fluent UI) | The chat SPA the user talks to: the streamed answer, its steps, and the in-chat components (sources, checklists, ticket forms and tables, profile). |
| Python (FastAPI, LangGraph) | The HTTP API and the agent: retrieval with citations, profile lookup, tickets, and the Bot Framework endpoint ([ADR 0008](docs/adr/0008-langgraph-agent-and-generative-ui.md)). |
| Python | Chunking the knowledge base into citation-tagged passages, and evaluation of answer quality. |

## Repository layout

| Path | Contents |
|---|---|
| `apps/web/` | The React SPA. |
| `apps/teams/` | The Teams app package source: manifest and icons, built and published by scripts in `scripts/`. |
| `apps/power-platform/` | The unmanaged solution source: the custom connector payload (generated from the OpenAPI document), the environment variable definition, and the empty deployment settings the pipeline fills. |
| `services/api/` | The Python API (uv project): the FastAPI app, the LangGraph agent, the bot, and their tests. |
| `services/ingest/` | The Python ingester (uv project): chunks `kb/` into passages with citation URLs and prints them as JSON (`--dry-run`). |
| `eval/` | The Python evaluation project (uv project): the golden question set and the quality gate. |
| `contracts/openapi/` | The OpenAPI document, the Spectral ruleset and the generation script. |
| `kb/` | The knowledge base articles. |
| `infra/terraform/bootstrap/` | The one-time Terraform root: the remote state backend and the deployment identity. |
| `infra/terraform/main/` | The Terraform root that owns every Azure resource. |
| `Dockerfile` | The single container image: the SPA built and copied into the API image. |
| `.dockerignore` | The image build context: only what the build stages read. |
| `.github/workflows/ci.yml` | The pull-request gate: contract regeneration drift check, lints, all test suites, and the end-to-end tests. |
| `.github/workflows/release.yml` | The release coordinator entrypoint: a thin locked wrapper — on pushes to `main` it takes the `shared-target-demo` lease and calls the reusable `release-candidate.yml` body, which validates everything through `ci.yml`, calls the component bodies for what changed, and runs the production legs behind the demo environment's approval. |
| `.github/workflows/release-candidate.yml` | The release body: component selection, the staging legs, evaluation, the summary and the approved production legs. Reusable-only, no triggers, no concurrency of its own. |
| `.github/workflows/app.yml` | Builds the container image into the GitHub Container Registry and deploys it to the staging container app when the release coordinator calls it. |
| `.github/workflows/infra.yml` | The infra entrypoint: a thin locked wrapper that checks the Terraform `main/` root on pull requests and plans or applies it on manual dispatch, holding the `shared-target-demo` lease for the whole run; the reusable `infra-candidate.yml` body applies staging, plans production before any approval, and applies exactly that saved plan after the demo environment's approval. |
| `.github/workflows/infra-candidate.yml` | The infra body: static checks, the staging plan and apply, and the saved production plan. Reusable-only, no triggers, no concurrency of its own. |
| `.github/workflows/ingest.yml` | The ingest entrypoint: a thin locked wrapper running on pull requests, the weekly schedule and manual dispatch, holding the `shared-target-demo` lease for the whole run; the reusable `ingest-candidate.yml` body fills the staging index, with the production index filled on the weekly run. |
| `.github/workflows/ingest-candidate.yml` | The ingest body: knowledge-base validation, the staging fill, the retrieval check and the scheduled production fill. Reusable-only, no triggers, no concurrency of its own. |
| `.github/workflows/power-platform.yml` | Packs the unmanaged solution on pull requests and imports it to staging once the staging environment variable is configured. |
| `.github/workflows/drift.yml` | A daily read-only plan of staging, production and the bootstrap root; it applies nothing, takes no lease, and fails with the plan in its summary when a plane differs from `main`. |
| `scripts/` | Small operational entry points: the local workflow runner, the headless bot conversation proof, the Teams package build and publish. |
| `docs/adr/` | Architecture decision records. |

## Contract-first API

`contracts/openapi/openapi.yaml` is the single source of truth for the
HTTP surface. Three artefacts are generated from it and committed: the
Python server's pydantic models (datamodel-code-generator), the
TypeScript client types (openapi-typescript), and the Power Platform
custom connector definition (swagger 2.0, without the streaming chat
operation a connector cannot consume). One script regenerates
everything:

```sh
sh contracts/openapi/generate.sh
```

CI regenerates on every pull request and fails if the committed
outputs drift from the document, so the contract and its consumers can
never disagree. The document is linted with Spectral:

```sh
npm run lint:openapi --prefix apps/web
```

## Local development

Prerequisites: `uv` (Python 3.13 is fetched automatically), Node 24,
and Azurite's table service for tickets (through `npx` or Docker).

```sh
# 1. Load the environment (a copy of .env.example runs on the stand-ins).
cp .env.example .env.local
set -a; . ./.env.local; set +a

# 2. Start the Azurite table service (keep it running).
npx --yes azurite@3 azurite-table --inMemoryPersistence --tableHost 127.0.0.1 --tablePort 10002

# 3. In a second terminal: run the API on http://localhost:5080.
APP_ENVIRONMENT=Development uv run --project services/api python -m itsupport

# 4. In a third terminal: run the SPA dev server (proxies /api to the API).
npm ci --prefix apps/web
npm run dev --prefix apps/web
```

With `STATIC_DIR=apps/web/dist` the API also serves the built SPA, so
`npm run build --prefix apps/web` plus step 3 is enough without the dev
server. Locally there is no sign-in. A fixed development user stands
in for Entra ID, and a deterministic stand-in model answers from `kb/`
through the same agent graph until Azure OpenAI and Azure AI Search
are configured. `STANDIN_STREAM_DELAY_MS=20` slows its token stream
down enough to watch. See ADR 0003 for how configuration selects real
versus stand-in implementations.

## Tests and checks

```sh
uv run --directory services/api pytest          # API and agent tests
npm test --prefix apps/web                      # SPA tests
uv run --directory services/ingest pytest       # ingester tests
uv run --directory eval pytest                  # quality-gate tests

# End to end: the built SPA against the API on its stand-ins and
# Azurite (started by Playwright), with axe on every page.
npm run build --prefix apps/web
(cd apps/web && npx playwright install chromium && npm run e2e)
```

Linting: `npm run lint --prefix apps/web` (Biome), and
`uv run ruff check` / `uv run ruff format --check` in each Python
project. `scripts/local-run lint` runs them all.

## Infrastructure and deployment

Two Terraform roots under `infra/terraform/` describe the Azure side.
`bootstrap/` creates the remote Terraform state backend and the
deployment identity the workflows assume; it is applied once,
locally, because nothing else can create the state store the
pipeline depends on. `main/` owns every application resource: Azure
OpenAI with a chat and an embedding model deployment, Azure AI
Search on the free tier holding the Terraform-managed knowledge-base
index, Table Storage for tickets, one Azure Container App that
scales to zero and serves production from its own hostname over a
free managed certificate the same root issues and binds, and the
Azure Bot registration that points Bot
Framework channels at the app's `/api/bot/messages` endpoint. The
bot's Microsoft App identity is the application's user-assigned
managed identity — the bot's app ID is that identity's client ID —
so channel messages authenticate without a client secret anywhere.
Azure access rides managed identities and
least-privilege role assignments; the one credential Terraform
handles is the search index's Azure OpenAI vectorizer key, which it
delivers through a write-only value that never lands in Terraform
state or output. See ADR 0004 for the decisions behind this shape.

The same root also describes **staging** under the `staging`
environment: a second apply of `infra/terraform/main/` with its own
prefix, resource group, and state key that consumes the shared search
service, AI Services account, container apps environment, and Entra
application by reference and duplicates the rest (container app,
identity, tickets account, bot). Staging applies before production in
the same workflow runs, so every change answers for itself in staging
first; its knowledge lives in its own index on the shared service.

Six workflows in `.github/workflows/` run the pipeline, across nine
files. Five own one component each; `release.yml` coordinates them on
pushes to `main`. Three files — `release.yml`, `ingest.yml` and
`infra.yml` — are thin entrypoints: each keeps its event triggers, owns
the one `shared-target-demo` concurrency group that serializes every
write to the shared demo target for its whole run, and calls a
reusable-only `*-candidate.yml` body that carries no triggers and no
concurrency of its own:

- `ci.yml` regenerates the contract outputs and fails on drift, runs
  the tests and lints of the API, the SPA, the ingester and the
  evaluation project, and runs the end-to-end tests against the API on
  its stand-ins; it gates every pull request.
- `infra.yml` checks the `main/` root on pull requests. A push to
  `main` that changes the root (or `scripts/terraform-inputs.py`)
  applies staging, then production after the demo environment's
  approval, and then starts the app release if the same push changed
  the app. Started by hand it plans staging and production, and with
  `release_candidate` it applies them the same way. Both planes read their inputs from
  `scripts/terraform-inputs.py`, the one definition of what the root is
  planned with. The production plan runs before any approval, is shown
  whole in the run summary, and must pass `scripts/plan-guard.py`: it
  stops on deletions, replacements, and changes to access, identity,
  redirect addresses or secrets unless the run names each in
  `expected_changes`. The approval applies exactly that saved plan,
  within two hours of planning. It authenticates to Azure over OpenID
  Connect with no stored cloud secrets.
- `app.yml` builds the one container image and stores it in the
  GitHub Container Registry — images live with the repository, not
  in a cloud registry — then points the staging container app at
  that image and verifies it there, when the release coordinator
  calls it.
- `ingest.yml` runs the knowledge-base ingester on a weekly schedule
  and on every change to the articles or the ingester; the staging
  index is filled first, the release coordinator checks retrieval
  against it, and the weekly run fills the production index, as does
  a hand-started run with `fill_production`. Either waits for the demo
  environment's approval. The evaluation it would use expires two
  hours after it was made, so an unapproved run cancels itself shortly
  before that and frees the shared lease; start a new run then.
- `power-platform.yml` packs the unmanaged solution from
  `apps/power-platform/` on every pull request, and — once the
  staging environment variable is configured — imports and publishes
  it to staging with federated authentication. The setup checklist is
  [docs/power-platform-setup.md](docs/power-platform-setup.md).
- `release.yml` runs on pushes to `main` that touch its paths, and
  by hand. It detects which components the commit changed against
  its parent and validates everything through `ci.yml`. Its single
  release policy promotes one thing, the app image: staging, the evaluation gate, a summary, then the container
  app update to the verified digest behind the demo environment's
  approval. That approval holds the shared lease while it waits, and
  the evaluation it applies expires two hours after it was made, so an
  `expire-unapproved` job cancels an unapproved run shortly before then
  and frees the lease; start a new release. Before any of that, its
  `infra-current` job plans both
  planes read-only and stops the release unless both plans are empty,
  so a release never waits on unapplied Terraform. A push that changes
  the infrastructure promotes nothing here: the Infra run of the same
  push applies it and starts the app release afterwards. A commit
  that also changes the knowledge base or the Power Platform solution
  is rejected before staging (`CONDITIONAL_COMPONENTS`,
  `CONDITIONAL_POWER_PLATFORM`), and so is a hand-started run on such
  a commit.

`drift.yml` plans every Terraform root each day, read-only and outside
the shared lease. Staging and production are planned in full, so a
change not applied yet and a change made outside Terraform both show.
Bootstrap is planned against its state without refresh, because the
deployment identity can neither read all of it live nor apply it. A
bootstrap change merged but not applied shows there, with the one
command the owner runs. Any drift fails the run, so GitHub reports it.

A merge that changes several components therefore reaches production
in steps, in this order:

1. **Infrastructure.** The push's Infra run applies staging, plans
   production and, after the demo environment's approval, applies that
   plan. A plan the guard stops is changed, or named in
   `expected_changes` on a hand-started Infra run with
   `release_candidate`; nobody applies production from a workstation.
2. **Knowledge base.** Start `ingest.yml` by hand: it fills the
   staging index from `main`. The app release's staging evaluation
   requires that index to hold the checked-out `kb/` and refuses
   otherwise ("indexed KB tree differs from checked-out KB"). The
   production index is filled only by the weekly run. The API reads
   an index filled before a chunking change, so production need not
   wait for it.
3. **App.** The Infra run starts `release.yml` with `release_app`
   once production is applied. Without an infrastructure change, the
   push's own Release run releases the app. A knowledge-base change in
   the same commit still needs a later `main` commit, or a hand-started
   release from one, whose own change selects no other component.

The image itself is built by `Dockerfile`: the SPA is built on Node
first and copied into the Python API image, so one image serves both. Terraform
creates the container app with a placeholder image and leaves the
image to `app.yml`: the app serves the placeholder until that
workflow's first run, and the freshly built image from then on.

The workflows also run on the workstation against staging before a
change is pushed: [docs/local-loop.md](docs/local-loop.md) carries
the setup and the one command per workflow, and every mutating step
(apply, registry push, production deploy) is gated so a local run
stops where its credentials end.

None of this is needed to run the application locally; the local
development section above covers the zero-Azure setup.

## Further reading

- [ADR 0001](docs/adr/0001-repository-layout.md) — why the repository is laid out this way.
- [ADR 0002](docs/adr/0002-contract-first-http-api.md) — the contract-first generation chain and the drift gate.
- [ADR 0003](docs/adr/0003-configuration-selects-implementation.md) — how configuration selects real implementations or stand-ins.
- [ADR 0004](docs/adr/0004-infrastructure-and-delivery.md) — the infrastructure and delivery decisions.
- [ADR 0005](docs/adr/0005-agent-in-code.md) — why the conversational agent
  is ordinary code, with the Power Platform agent banked.
- [ADR 0006](docs/adr/0006-optional-sign-in.md) — optional sign-in,
  the guest caller and the rate limit.
- [ADR 0007](docs/adr/0007-releasable-delivery-and-a11y.md) — the
  pipeline's entrypoint/candidate shape, its release-evidence chain,
  caller-event gates, and the accessible conversation feed.
- [ADR 0008](docs/adr/0008-langgraph-agent-and-generative-ui.md) — the
  Python LangGraph agent, the typed generative UI and the evaluation
  of the alternatives, and the bounds on model calls a question.
- [The conversational agent](docs/agent.md) — the bot, its intents, its
  channels, and the headless proof.
- [Local workflow runs](docs/local-loop.md) — running the
  deployment workflows on the workstation against staging before a
  push.
- [Copilot Studio agent design](docs/copilot-studio-agent.md) — the
  banked Power Platform agent's design: its escalation topic and its
  agent flow.
- [Power Platform setup checklist](docs/power-platform-setup.md) —
  the one-time environment setup and verification for the banked
  path.

## Third-party fonts

The web app bundles IBM Plex Sans and IBM Plex Mono (© IBM Corp.,
SIL Open Font License 1.1), through the `@fontsource-variable/ibm-plex-sans`
and `@fontsource/ibm-plex-mono` packages, whose `LICENSE` files carry the
licence text. The repository's own licence does not cover them.
