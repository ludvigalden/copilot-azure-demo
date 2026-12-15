# 0004 - Infrastructure and delivery

- **Status:** Accepted
- **Date:** 2026-10-02

## Context

The application runs in Azure, and the repository carries its whole
delivery: the resources exist because text in this repository
describes them, and a merge to `main` can rebuild both the resources
and the image. Three constraints shape how. The deployment sits idle
most of the time, so idle cost and idle surface should be near zero.
No long-lived cloud credential should exist to store, rotate or
leak — not in the repository, not in the workflow runner. And the
first provisioning run faces a circular dependency: the tool that
describes the resources needs a state store, which is itself a
resource.

## Decision

Two Terraform roots split provisioning at the circular dependency.
`infra/terraform/bootstrap/` runs once, locally: it creates the state
storage account and the deployment identity, then migrates its own
state into the account it just created. `infra/terraform/main/` owns
every application resource — the Azure OpenAI account with its chat
and embedding model deployments, the Azure AI Search service and the
knowledge-base index, the Table Storage account behind the ticket
store, the container app and its environment, and the Entra
applications for sign-in — and the pipeline applies it from then on.
One local apply stands between an empty subscription and a
pipeline-runnable environment; everything after it is reviewed text.

The workflows authenticate to Azure with OpenID Connect. The
bootstrap root creates one Entra application with a federated
credential trusting a single repository environment, and grants it
exactly the rights the main root needs: contributor and role
administration on the one application resource group — which the
bootstrap root creates so the grants can be scoped to it — access to
the one state container, and directory rights scoped to the
applications it creates itself. Each run exchanges its own job token
for Azure tokens; no cloud secret is stored in the repository, in
the runner, or anywhere else.

The container image is stored in the GitHub Container Registry. The
workflows already authenticate to GitHub, so the image push reuses
the repository's own token, and no second registry credential
exists. One image carries the SPA and the API together: a change is
reviewed as one unit and ships as one unit.

The application runs on a single Azure Container App on the
Consumption plan, scaling from zero replicas when idle to one under
load. An idle deployment costs no compute; a request pays a cold
start instead. Terraform creates the app with a placeholder image
and then never modifies the image — pointing the app at a new image
is the delivery workflow's job, on every run.

The knowledge-base index fits inside the Azure AI Search free tier,
so the search service costs nothing. The service accepts Entra
identities on its data plane, so the application identity and the
deployment identity read and write the index through role
assignments rather than query keys.

One integration uses a key: the index's vectorizer calls the
embedding deployment with the Azure OpenAI account's key. Terraform
passes it through a write-only attribute that is sent to the search
service's API and nowhere else — the key is absent from Terraform
state, from plan output and from every output value. Every storage
account in the deployment runs with shared-key access disabled, and
the application's Azure access rides managed identities rather than
keys.

## Consequences

- The environment is rebuildable from the repository alone: after
  the one local bootstrap apply, the roots describe every resource
  and the workflows are the only writer.
- A pull request that changes infrastructure produces a plan and
  nothing else; the apply belongs to `main`, so the distance between
  reviewed and running state is visible in a plan before it is
  committed.
- The container app serves a placeholder image until the delivery
  workflow's first run; from that run on, the workflow replaces the
  image on every change it covers.
- Scaling to zero trades cold-start latency for an idle cost of
  nothing, which matches how a demo is actually used.
- The free tier bounds the search service (one service per
  subscription, a 50 MB index); the paid tier stays a one-line
  variable change if the corpus outgrows it.

## Amendment — 2026-10-05

Pull requests perform credential-free static validation and a non-publishing
image build, not a cloud plan. Reusable workflows inherit the caller event;
`release_candidate` explicitly selects their trusted main-branch cloud legs.
The protected `demo` environment and its reviewer remain unchanged.

The release coordinator builds one image, labels its immutable source, and
stages its canonical digest. Before approval, it runs readiness, asset MIME,
browser theme and bot conversation checks for a selected app, then evaluates
all 15 golden questions for selected app, KB or evaluation changes. Weekly
production ingestion also requires staging retrieval and the same evaluator.
These jobs use the existing judge key and OIDC Search access; no PR runs live AI.

`eval/release.py` captures the ready revision, OCI source, immutable KB tree and
exact chunks, index definition and snapshot, model deployments and versions,
dataset and provider/judge prompt hashes, and workflow run attempt. Capture must
match before and after evaluation. Promotion checks expiry and re-captures
staging immediately before mutation; an unavailable binding or changed candidate
fails closed. Approval artifacts retain the full candidate and results, identify
performed and unavailable checks, and mark selected components awaiting approval.
Production uses that image digest and hash-checks the privately saved Terraform
plan rather than building or planning again.

Each question requires groundedness at least 4, mean relevance at least 4, and
an expected citation among the first 3. Attempts are capped at 4 answer and 6
judge calls per question, 150 total. Answer reservations are capped at 15,360
output tokens with an enforced 256-token API completion limit. Judge requests
reserve input bytes plus 300 output tokens, at most 8,000 input bytes per
request and 150,000 reserved/actual combined prompt and completion tokens per
run. A monotonic 900-second deadline and 20-minute job timeout bound execution;
evidence expires two hours after its start. Malformed or partial evidence fails.

CI still owns the staged image build; locally built staging deployment remains
unavailable as described in `docs/local-loop.md`. Delegated Graph/OBO proof is
separate manual evidence, not a release claim. Concurrency serializes active
runs but replaces pending runs rather than guaranteeing a durable queue.
Workflow consolidation, local-image deployment, rollback, previews, blue-green,
versioned indexes and managed downstream Power Platform remain separate work.

## Amendment — 2026-10-05: saved-plan freshness

Saved plans carry schema, byte hash, creation and expiry timestamps, source,
run ID, run attempt, plan ID and a release-candidate hash. The candidate hash
binds source, selected components and run/attempt before planning. Plans and
metadata use immutable per-attempt private blob paths; the approval manifest
and summary display all metadata. Apply compares private metadata with that
manifest, verifies candidate/source/run/attempt and bytes, and rejects expiry
immediately before Terraform. Plan and evaluation use one named 7,200-second
freshness constant. Expiry or mismatch stops apply: regeneration requires a
fresh run/attempt, a new plan summary and its own protected-environment approval;
apply never regenerates a plan under an earlier approval.

## Amendment — 2026-10-05: shared-target serialization

Release, Ingest and Infra are thin entrypoints that each own the one
`shared-target-demo` concurrency group with `cancel-in-progress: false`;
their bodies are reusable-only `*-candidate.yml` workflows that declare
no event triggers and no concurrency at any depth. The lease therefore
spans the whole entrypoint run — validation, the staging legs,
evaluation, the summary, the approval wait, the pre-apply recheck and
every promotion leg — and a standalone ingest run (pull request, weekly
schedule, manual) or infra run (pull request, manual) queues behind an
in-flight release of any component instead of overlapping it. The
release body calls the ingest and infra bodies directly, never the
locked entrypoints, so one run acquires the lease exactly once; a
workflow-level group inside a called body would either make a run wait
on itself or be silently ignored, and no semantics about callee-side
concurrency is relied on — GitHub's
[concurrency groups](https://docs.github.com/en/rest/actions/concurrency-groups)
document lease behavior around reusable workflows without a verbatim
normative called-workflow rule, so the design rests only on documented
caller-side behavior. GitHub's queue keeps a single pending run per
group and replaces it rather than guaranteeing a durable backlog, so a
third simultaneous entrypoint can still be dropped; serialization is
the guarantee, backlog retention is not. The distinct component job
groups (`app-staging`, `ingest-staging`, `infra-staging`,
`infra-demo`, `deploy-demo`, `pp-staging`, `pp-demo`) remain as
defense in depth.

## Amendment — 2026-10-06: measured evaluation sizing

Run 37486347804 (evaluation-only push) measured the live question loop:
warm-up 32.1s, first question 65.8s, then a steady 116.2-119.0s per question
(mean ~117.6s, answer+judge+capture) across six questions that all passed
answer and judge with HTTP 200. The 900-second deadline and its 780-second
produce budget held ~6.5 questions and failed closed at question 7
("evaluation deadline reached before backoff"); the endpoint was healthy
throughout, so the miss was capacity, not quality. Fifteen sequential
questions need ~1,760s of produce wall clock. The deadline is now 2,400
seconds — 15 x ~120s measured per-question cost (steady state plus pacing)
plus warm-up, capture and the 120s reserve, with drift headroom — the
produce budget and the gate's recorded-budget ceiling are
2,400 - 120 = 2,280 seconds, and both eval-carrying jobs (`release-eval`
and the weekly `scheduled-eval`) carry `timeout-minutes: 45` (2,400s plus
checkout, dependency sync, login and upload). Attempt and token caps are
unchanged: they are sized by the 15-question count, not by the clock.

## Amendment — 2026-12-12: 24 questions, derived budgets

The golden set has 24 questions, and the gate's budgets are derived
from that count in `eval/gate.py` instead of being written out:

- **Attempts:** 4 answer and 6 judge attempts a question, 240 in all.
- **Answer reservation:** 24,576 output tokens (24 x 4 x 256).
- **Judge reservation:** 240,000 tokens.
- **Deadline:** 3,600 seconds, about 24 x 120 s measured per question
  plus warm-up and capture. The produce budget and recorded-budget
  ceiling are 3,600 - 120 = 3,480 seconds.
- **Timeouts:** the eval-carrying jobs' `timeout-minutes` are 65.

Each answer attempt is one `/api/answers` request, which makes at most
four model calls (ADR 0008). The 256-token completion limit applies to
the answer call, which the release capture checks in the agent's
prompts module. The chat deployment's capacity is raised to 20 so that
those calls do not throttle the run.

## Amendment — 2026-12-15: production applied by the Infra workflow

Production Terraform was applied by hand from a workstation, with inputs
copied from the workflows, and the two drifted apart. The Infra
workflow now applies it:

- **One definition of the inputs.** `scripts/terraform-inputs.py` names
  where every variable and backend setting of `infra/terraform/main`
  comes from in each plane. A test fails when the root gains a variable
  the script neither passes nor lists as deliberately left at its
  default.
- **Planned before approval.** The production plan job runs in the
  ungated `staging` environment, which the same deployment identity
  trusts, and reads production's inputs from repository-level
  `PRODUCTION_*` variables and secrets. A job in `demo` would wait for
  approval before it could plan, so the approver would approve an
  unseen plan.
- **A guard on the plan.** `scripts/plan-guard.py` stops a plan with a
  deletion, replacement or forget, a change to access (role
  definitions and assignments, app role assignments, grants, owners,
  federated credentials, credentials), an in-place identity,
  redirect-address or secret change, or an empty prior state, unless
  the run names each risky change in `expected_changes`. Staging runs
  the same guard as a report.
- **The approved apply.** The plan is shown whole in the run summary
  and saved privately under the saved-plan freshness rules above. The
  `demo` job verifies it and applies exactly it; it never plans again.

The release's own approval (`conditional-production`) stays the only
`demo` job in the release run, so infrastructure is applied in an Infra
run before the app release that depends on it:

- A push to `main` that changes the main root (or the inputs script)
  starts an applying Infra run. Its Release run promotes nothing; once
  production is applied, or has nothing to apply, the Infra run starts
  the app release by dispatch if the push changed the app. The
  dispatched run waits for the shared lease until the Infra run ends.
- Infrastructure is no longer a release component the route sees.
  Instead the release's `infra-current` job plans both planes
  read-only, with the same inputs, before the app reaches staging, and
  stops the release unless both plans are empty. A release therefore
  never reaches the approval capture against unapplied Terraform.

## Amendment — 2026-12-15: an unapproved run frees the lease

A production leg waits for the demo environment's approval while its run
holds the shared-target lease, and the evaluation it applies expires two
hours after it was made. A weekly Ingest run waited about 13 hours,
blocked every Infra and Release run, and then failed its freshness
recheck without writing anything.

An `expire-unapproved` job now runs beside each waiting production leg
(Ingest's `push` and the release's `conditional-production`). It reads
the evaluation's own `release_evidence.expires_at` and, two minutes
before it, cancels the run if the production leg has not started, which
frees the lease. It ends at once when the leg starts, carries no
environment and uploads nothing, so the release's approval proof (one
`demo` job, one review owner) is unchanged. The approval itself is
unchanged: approving in time starts the leg as before. A release
approved after the expiry can no longer take the bounded refresh
described above, because the run is cancelled first; a new release
replaces it.

A hand-started Ingest can also fill production (`fill_production`),
behind the same approval.
