#!/bin/sh
# Structural and behavioural assertions on the release gate chain in the
# Release workflow, as it is now: the release body (release-candidate.yml)
# validates, checks Terraform is applied, builds and evaluates the app on
# staging, binds the proofs to a release identity (release-summary), captures
# the approval baseline, and promotes only from conditional-production behind
# the demo environment. Infra and ingest production legs live in their own
# bodies (see test-shared-target-serialization.sh).
set -eu

cd "$(git rev-parse --show-toplevel)"
workflow=.github/workflows/release.yml
body=.github/workflows/release-candidate.yml
infra_body=.github/workflows/infra-candidate.yml
app_workflow=.github/workflows/app.yml

fail() {
    echo "FAIL: $1" >&2
    exit 1
}

for f in "$workflow" "$body" "$infra_body" "$app_workflow"; do
    [ -f "$f" ] || fail "$f is missing"
done

if python3 -c 'import yaml' >/dev/null 2>&1; then
    python3 - "$workflow" "$app_workflow" "$body" "$infra_body" <<'PY' || exit 1
import itertools
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

doc = yaml.safe_load(Path(sys.argv[1]).read_text())
app_text = Path(sys.argv[2]).read_text()
app_doc = yaml.safe_load(app_text)
cand = yaml.safe_load(Path(sys.argv[3]).read_text())
infra_doc = yaml.safe_load(Path(sys.argv[4]).read_text())

failures = []


def check(ok, message):
    if not ok:
        failures.append(message)


jobs = cand.get("jobs") or {}
app_jobs = app_doc.get("jobs") or {}


def needs_of(job):
    needs = job.get("needs") or []
    return [needs] if isinstance(needs, str) else list(needs)


def evaluate(expr, results, outputs, event="push", main=True, act=False,
             failed=False, cancelled=False):
    """Evaluate the gate subset of GitHub expressions.

    Job results and outputs come from the caller's maps; status
    functions collapse to their given values. Only !, &&, ||, ==, !=,
    parentheses and string literals appear beyond the substitutions.
    """
    text = expr.strip()
    if text.startswith("${{") and text.endswith("}}"):
        text = text[3:-2].strip()
    text = re.sub(
        r"(?:needs\.)?([A-Za-z][\w-]*)\.result == 'success'",
        lambda m: str(results.get(m.group(1), True)),
        text,
    )
    text = re.sub(
        r"(?:needs\.)?([A-Za-z][\w-]*)\.outputs\.([A-Za-z_]\w*) == 'true'",
        lambda m: str(outputs.get((m.group(1), m.group(2)), False)),
        text,
    )
    text = text.replace("always()", "True")
    text = text.replace("!failure()", str(not failed))
    text = text.replace("!cancelled()", str(not cancelled))
    text = text.replace("failure()", str(failed))
    text = text.replace("cancelled()", str(cancelled))
    text = text.replace("!github.event.act", str(not act))
    text = text.replace("github.event_name", repr(event))
    text = text.replace(
        "github.ref", repr("refs/heads/main" if main else "refs/heads/topic")
    )
    text = text.replace("!=", "\x00")
    text = text.replace("!", " not ").replace("&&", " and ")
    text = text.replace("||", " or ").replace("\x00", "!=")
    for bad in ("import", "__", "lambda", "open(", "eval", "exec", "getattr"):
        if bad in text:
            raise SystemExit(f"unexpected construct in condition: {expr!r}")
    # Builtins are stripped and dangerous constructs rejected above, so only a
    # plain boolean expression reaches eval.
    return bool(eval(text, {"__builtins__": {}}, {}))


def job_runs(job, results, outputs, **context):
    """Model GitHub's implicit success() guard, including skipped needs."""
    expr = str(job.get("if") or "True")
    explicit_status = re.search(r"(?:always|failure|cancelled|success)\(\)", expr)
    if not explicit_status and any(
        not results.get(name, True) for name in needs_of(job)
    ):
        return False
    if explicit_status and context.get("cancelled"):
        return False
    return evaluate(expr, results, outputs, **context)


# (a) The chain exists, and a production write has exactly one home.
for name in ("changes", "validate", "infra-current", "app-release",
             "release-eval", "release-summary", "approval-capture",
             "expire-unapproved", "conditional-production"):
    check(name in jobs, f"job '{name}' is missing")
for name in ("ingest-release", "infra-release", "pp-release", "deploy-production",
             "infra-apply", "ingest-production", "pp-production"):
    check(name not in jobs,
          f"job '{name}' is back in the release body: a production write "
          "belongs to conditional-production or to the infra and ingest bodies")
check(needs_of(jobs.get("app-release") or {}) == ["changes", "validate", "infra-current"],
      "app-release no longer waits for validation and the applied-Terraform check")
check(needs_of(jobs.get("release-summary") or {}) == ["changes", "app-release", "release-eval"],
      "release-summary no longer needs the build and the evaluation")
check(needs_of(jobs.get("approval-capture") or {}) == ["changes", "release-summary"],
      "approval-capture no longer follows the summary")
check({"release-summary", "approval-capture"} <= set(needs_of(jobs.get("conditional-production") or {})),
      "conditional-production does not need the summary and the approval capture")

# (b) The production job is bound to the protected demo environment, and
# nothing else in the body is: only it may write production.
legs = (jobs.get("conditional-production") or {})
env = legs.get("environment")
check((env.get("name") if isinstance(env, dict) else env) == "demo",
      "conditional-production does not run under the demo environment")
for name, job in jobs.items():
    e = job.get("environment")
    e = e.get("name") if isinstance(e, dict) else e
    check(name == "conditional-production" or e != "demo",
          f"{name} runs under the demo environment, which only promotion may")

# (c) The summary condition keeps fail-closed status terms and needs both
# the build and the evaluation to have succeeded.
summary = jobs.get("release-summary") or {}
summary_if = str(summary.get("if") or "")
for term in ("always()", "!failure()", "!cancelled()",
             "needs.app-release.result == 'success'",
             "needs.release-eval.result == 'success'"):
    check(term in summary_if, f"the release-summary condition lost {term!r}")

# (d) The evidence step binds the staging proofs to the release identity
# and fails closed: it runs before the upload, refuses every missing or
# failing proof, and refuses an image that is not the built digest.
steps = summary.get("steps") or []
names = [str(s.get("name", "")) for s in steps]
bind = [s for s in steps if str(s.get("name", "")).startswith("Bind actual staging proofs")]
check(len(bind) == 1, "the summary has no single proof-binding step")
upload_at = next((i for i, s in enumerate(steps)
                  if "upload-artifact" in str(s.get("uses", ""))), None)
bind_at = names.index(bind[0]["name"]) if bind else -1
check(upload_at is not None and 0 <= bind_at < upload_at,
      "the proof binding does not run before the artifact upload")
upload = steps[upload_at] if upload_at is not None else {}
check((upload.get("with") or {}).get("if-no-files-found") == "error",
      "the identity upload no longer fails when a file is missing")
bind_step = bind[0] if bind else {}
bind_run = str(bind_step.get("run") or "")
for term in ('[ "$READINESS" = true ]', '[ "$SMOKE" = pass ]', '[ "$BOT" = pass ]',
             '[ "$ASSETS" = pass ]', '[ "$THEME" = pass ]', "exit 1",
             "staging image binding differs", "release-identity.json",
             "component_status", "staging_verification"):
    check(term in bind_run, f"the proof binding lost {term!r}")
bind_env = bind_step.get("env") or {}
check({"APP_DIGEST", "READINESS", "SMOKE", "BOT", "ASSETS", "THEME"} <= set(bind_env),
      "the proof binding does not read every staging proof")

digest = "sha256:" + "a" * 64
good = {"APP_DIGEST": digest, "READINESS": "true", "SMOKE": "pass", "BOT": "pass",
        "ASSETS": "pass", "THEME": "pass", "GITHUB_SHA": "b" * 40,
        "GITHUB_REPOSITORY": "fixture/repo"}
shell_script = "\n".join(
    line[10:] if line.startswith("          ") else line.strip()
    for line in bind_run.splitlines()
)


def bind_shell(env_overrides, candidate_image=None):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory)
        (path / "evidence").mkdir()
        image = candidate_image or ("ghcr.io/fixture/repo@" + digest)
        (path / "evidence/candidate.json").write_text(json.dumps({"image": image}))
        env = {**os.environ, **good, **env_overrides}
        result = subprocess.run(["/bin/bash", "-eu", "-c", bind_run], cwd=directory,
                                env=env, capture_output=True)
        manifest = None
        if (path / "release-identity.json").exists():
            manifest = json.loads((path / "release-identity.json").read_text())
        return result.returncode, manifest


rc, manifest = bind_shell({})
check(rc == 0, "valid staging proofs were rejected by the binding")
if manifest:
    check(manifest["image"] == "ghcr.io/fixture/repo@" + digest
          and manifest["source_commit"] == "b" * 40,
          "the identity does not carry the built image and the source commit")
    check(manifest["staging_verification"] == {k: good[k] for k in
          ("READINESS", "SMOKE", "BOT", "ASSETS", "THEME")},
          "the identity does not record the staging proofs")
    check(manifest["component_status"] == {"power_platform": "skipped_not_selected"},
          "the identity does not record that Power Platform was not selected")
    check("released" not in json.dumps(manifest["component_status"]),
          "the preapproval identity claims a release")
controls = 0
for key, wrong in (("READINESS", ""), ("READINESS", "false"), ("SMOKE", ""),
                   ("SMOKE", "fail"), ("BOT", ""), ("BOT", "fail"),
                   ("ASSETS", ""), ("ASSETS", "fail"), ("THEME", ""),
                   ("THEME", "fail")):
    rc, manifest = bind_shell({key: wrong})
    check(rc != 0 and manifest is None,
          f"negative control: proof {key}={wrong!r} was admitted")
    controls += 1
rc, manifest = bind_shell({"APP_DIGEST": "sha256:" + "c" * 64})
check(rc != 0 and manifest is None, "negative control: another digest was admitted")
rc, manifest = bind_shell({}, candidate_image="ghcr.io/fixture/repo@sha256:" + "d" * 64)
check(rc != 0 and manifest is None,
      "negative control: a candidate with another image was admitted")
controls += 2
print(f"proof-binding controls: valid evidence passes, {controls} negative controls refuse")

# (e) The caller-event, ref and ACT matrix: each job of the chain runs
# exactly when the trusted-event conditions and the app selection say.
selected_terms = ("needs.changes.outputs.app == 'true'",)
for job_name in ("infra-current", "app-release"):
    for term in selected_terms:
        check(term in str((jobs.get(job_name) or {}).get("if") or ""),
              f"the {job_name} condition lost {term!r}")
trusted_gate = ("github.event_name != 'pull_request' "
                "&& github.ref == 'refs/heads/main'")
for leg in ("build-publish", "deploy-staging"):
    check(str((app_jobs.get(leg) or {}).get("if") or "") == trusted_gate,
          f"the app {leg} condition is not the trusted caller-event gate")
check("== 'workflow_call'" not in app_text,
      "the dead workflow_call gate still appears in app.yml")
check("workflow_call" in app_text, "the app workflow_call trigger is missing")
check("if: github.event_name == 'pull_request'" in app_text,
      "the app pull-request build gate is missing")

matrix_rows = 0
for event, main, act, app, other in itertools.product(
    ("push", "workflow_dispatch", "schedule", "pull_request"),
    (False, True), (False, True), (False, True), (False, True),
):
    outputs = {("changes", "app"): app, ("changes", "kb"): other,
               ("changes", "evaluation"): other, ("changes", "infra"): other,
               ("changes", "power_platform"): other}
    context = dict(event=event, main=main, act=act)
    trusted = event != "pull_request" and main
    results = {"changes": True, "validate": True}
    expected = {
        "infra-current": trusted and app,
        "app-release": trusted and app,
        "release-eval": trusted and not act and app,
        "release-summary": trusted and not act and app,
        "approval-capture": trusted and not act and app,
        "expire-unapproved": trusted and not act and app,
        "conditional-production": trusted and not act and app,
    }
    for name in ("infra-current", "app-release", "release-eval", "release-summary",
                 "approval-capture", "expire-unapproved", "conditional-production"):
        actual = job_runs(jobs[name], results, outputs, **context)
        check(actual == expected[name],
              f"matrix {name} {context} app={app} other={other}: "
              f"expected={expected[name]} actual={actual}")
        results[name] = actual
        matrix_rows += 1
    for name in ("build-publish", "deploy-staging"):
        actual = evaluate(str(app_jobs[name]["if"]), {}, {}, **context)
        check(actual == trusted,
              f"app matrix {name} {context}: expected={trusted} actual={actual}")
        matrix_rows += 1
print(f"caller-event/ref/ACT/selection matrix: {matrix_rows} expected/actual comparisons")

# (f) The matrix kills a lost trust gate and a lost implicit-skip guard,
# and no leg admits a cancelled or failed release.
control_outputs = {("changes", "app"): True}
control_results = {"changes": True, "validate": True, "infra-current": True,
                   "app-release": True, "release-eval": True,
                   "release-summary": True, "approval-capture": True}
mutated = dict(jobs["release-eval"])
mutated["if"] = str(mutated["if"]).replace("github.event_name != 'pull_request'", "True")
check(job_runs(mutated, control_results, control_outputs, event="pull_request"),
      "trust-gate mutation was not detected by the PR negative control")
mutated = dict(jobs["conditional-production"])
mutated["if"] = str(mutated["if"]).replace("needs.approval-capture.result == 'success'", "True")
check(job_runs(mutated, {**control_results, "approval-capture": False}, control_outputs),
      "approval-capture mutation was not detected by the skipped-capture control")
check(not job_runs(jobs["conditional-production"],
                   {**control_results, "approval-capture": False}, control_outputs),
      "promotion ran although the approval capture did not succeed")
check(not job_runs(jobs["conditional-production"],
                   {**control_results, "release-summary": False}, control_outputs),
      "promotion ran although the release summary did not succeed")
for name in ("release-eval", "release-summary", "approval-capture", "conditional-production"):
    check(not job_runs(jobs[name], control_results, control_outputs, cancelled=True),
          f"{name} admitted a cancelled release")
    check(not job_runs(jobs[name], control_results, control_outputs, failed=True),
          f"{name} admitted a failed release")

# (g) The promotion job keeps its order and its recorded outcome: the
# approved bytes are consumed before cloud authentication, promotion
# precedes the readiness wait, the HTTP smoke and the bot proof, and the
# outcome is recorded whatever happened.
promo_steps = legs.get("steps") or []
promo_names = [str(s.get("name") or s.get("uses") or "") for s in promo_steps]


def at(prefix):
    return next((i for i, n in enumerate(promo_names) if n.startswith(prefix)), -1)


order = [at("Verify same-run bytes"), at("azure/login"), at("Compare original dependencies"),
         at("Wait for the approved image"), at("Smoke the production HTTP surface"),
         at("Prove the production knowledge answer")]
check(all(i >= 0 for i in order) and order == sorted(order),
      f"the promotion steps are missing or out of order: {order}")
record = next((s for s in promo_steps
               if str(s.get("name", "")).startswith("Record actual conditional")), {})
check(str(record.get("if") or "") == "always()",
      "the promotion outcome is not recorded whatever happened")
record_run = str(record.get("run") or "")
check('"$UPDATED" = true' in record_run and '"$READINESS" = success' in record_run
      and '"$SMOKE" = success' in record_run and '"$BOT" = success' in record_run
      and "outcome=succeeded" in record_run,
      "a promotion counts as succeeded without readiness, smoke and the bot proof")
check("claim" in str(cand.get("on", cand.get(True)))
      or "conditional_claim" in str(cand.get("on", cand.get(True))),
      "the release body no longer takes the conditional claim")

# (h) The release workflow_dispatch declares the intentional release
# inputs, defaulting to false; the changes job refuses off-main
# dispatches first, and keeps the changed-path arms.
on_block = doc.get(True) if True in doc else (doc.get("on") or {})
dispatch_inputs = (on_block.get("workflow_dispatch") or {}).get("inputs") or {}
for key in ("release_app", "release_kb"):
    flag = dispatch_inputs.get(key) or {}
    check(flag.get("type") == "boolean", f"the {key} dispatch input is not a boolean")
    check(flag.get("default") is False, f"the {key} dispatch input does not default to false")
change_steps = (jobs.get("changes") or {}).get("steps") or []
refusal = change_steps[0] if change_steps else {}
check(refusal.get("name") == "Refuse intentional releases off main",
      "the changes job does not refuse off-main dispatches as its first step")
check(str(refusal.get("if") or "") == ("github.event_name == 'workflow_dispatch' "
      "&& github.ref != 'refs/heads/main'"), "the refusal step fires on the wrong event or ref")
check("exit 1" in str(refusal.get("run") or "") and "github.ref" in str(refusal.get("run") or ""),
      "the refusal step does not exit 1 naming the offending ref")
filter_run = str(next((s for s in change_steps if s.get("id") == "filter"), {}).get("run") or "")
for arm in ("services/api/*|apps/web/*|contracts/*|Dockerfile|.dockerignore)",
            "kb/*|services/ingest/*)", "infra/terraform/main/*|scripts/terraform-inputs.py)",
            "apps/power-platform/*)", "eval/*)"):
    check(arm in filter_run, f"the changed-path arm {arm!r} is missing")
for term in ('[ "${{ github.event_name }}" = "workflow_dispatch" ]',
             '[ "${{ github.event.inputs.release_app }}" = "true" ]',
             '[ "${{ github.event.inputs.release_kb }}" = "true" ]'):
    check(term in filter_run, f"the dispatch guard {term!r} is missing from the filter")
check('[ "${{ github.event_name }}" = "push" ] && [ "$infra_changed" = true ]' in filter_run
      and "app_changed=false" in filter_run,
      "a push that changes infrastructure no longer leaves the release to the Infra run")

# (i) The infra production leg applies only a fresh saved plan: the
# freshness verification runs immediately before the apply, the apply never
# regenerates a plan, is bound to the approved manifest, and per-attempt
# plan paths keep a fixed plan blob from surviving.
apply_steps = (infra_doc["jobs"].get("production-apply") or {}).get("steps") or []
verify = next((s for s in apply_steps if s.get("name") == "Verify the saved plan"), {})
apply = next((s for s in apply_steps if s.get("name") == "Apply the approved plan"), {})
check(bool(verify) and bool(apply), "the verify and apply steps are missing")
names_in_order = [s.get("name") for s in apply_steps]
if verify and apply:
    check(names_in_order.index("Verify the saved plan") < names_in_order.index("Apply the approved plan"),
          "the saved plan is not verified before the apply step")
    verify_run = str(verify.get("run") or "")
    check("plan-evidence.py verify" in verify_run or "plan-evidence.py verify" in str(apply.get("run")),
          "no plan freshness verification before the apply")
apply_run = str(apply.get("run") or "")
check("terraform apply" in apply_run, "the apply step does not apply")
check(" plan " not in apply_run and "terraform plan" not in apply_run,
      "apply must never regenerate a plan")
# The saved plan is bound to the approved plan metadata (the production
# plan job's output, approved at the demo environment), to this run and
# attempt, and to the source commit; the apply step follows the
# verification directly and applies the saved plan file only.
for term in ("plan-evidence.py verify", "--approved approved.json",
             '--source "$GITHUB_SHA"', '--run-id "$GITHUB_RUN_ID"',
             '--attempt "$GITHUB_RUN_ATTEMPT"', "--candidate", "--plan tfplan",
             "--metadata plan-metadata.json"):
    check(term in str(verify.get("run")),
          f"the saved plan verification lost {term!r}")
if verify and apply:
    check(names_in_order.index("Apply the approved plan")
          == names_in_order.index("Verify the saved plan") + 1,
          "a step sits between the plan verification and the apply")
check("terraform apply -input=false tfplan" in apply_run,
      "the apply does not apply exactly the saved plan file")
save = next((s for p in (infra_doc["jobs"].get("production-plan") or {}).get("steps") or []
             for s in [p] if s.get("name") == "Save the plan for the approved apply"), {})
check("tfplans/$plan_id.tfplan" in str(save.get("run")) and "tfplans/$plan_id.json" in str(save.get("run")),
      "private plan and metadata paths are not per-attempt")
check("tfplans/demo.tfplan" not in str(doc) + str(cand) + str(infra_doc),
      "a fixed plan blob survived")

# (j) The entrypoint is a thin locked wrapper and the body is a
# reusable-only, lease-free workflow that calls only the CI and app
# bodies, never a locked entrypoint.
check(set(on_block) == {"push", "workflow_dispatch"},
      f"the release wrapper triggers drifted: {sorted(on_block)}")
check(on_block["push"].get("branches") == ["main"],
      "the release wrapper push trigger does not target main only")
check(isinstance(on_block["push"].get("paths"), list)
      and ".github/workflows/**" in on_block["push"]["paths"],
      "the release wrapper push paths lost the workflow arm")
wrapper_conc = doc.get("concurrency") or {}
check(wrapper_conc.get("group") == "shared-target-demo"
      and wrapper_conc.get("cancel-in-progress") is False,
      "the release wrapper does not hold the shared-target lease with "
      "cancel-in-progress false")
wrapper_jobs = doc.get("jobs") or {}
check(sorted(wrapper_jobs) == ["release"],
      f"the release wrapper is not a single-job entrypoint: {sorted(wrapper_jobs)}")
release_job = wrapper_jobs.get("release") or {}
check(str(release_job.get("uses", "")).endswith("/release-candidate.yml"),
      "the release wrapper does not call the release candidate body")
check(release_job.get("secrets") == "inherit",
      "the release wrapper call does not inherit secrets")
check(release_job.get("permissions", {}).get("packages") == "write"
      and release_job.get("permissions", {}).get("id-token") == "write",
      "the release wrapper call does not grant the component legs their scopes")
check(release_job.get("permissions", {}).get("actions") == "write",
      "the release wrapper call does not let expire-unapproved cancel a run")
body_on = cand.get(True) if True in cand else (cand.get("on") or {})
check(set(body_on) == {"workflow_call"},
      f"the release candidate body is not reusable-only: {sorted(body_on)}")
check("concurrency" not in cand,
      "the release candidate body declares a workflow-level concurrency block")
body_uses = {str(job.get("uses", "")).rsplit("/", 1)[-1]
             for job in jobs.values() if isinstance(job.get("uses"), str)}
check(body_uses == {"ci.yml", "app.yml"},
      f"the release body does not call exactly the CI and app bodies: {sorted(body_uses)}")
check(not body_uses & {"release.yml", "ingest.yml", "infra.yml"},
      "the release body calls a locked entrypoint instead of a body")

if failures:
    for message in failures:
        print(f"FAIL: {message}", file=sys.stderr)
    raise SystemExit(1)
print("ok: the release summary binds proofs fail-closed, promotion is behind "
      "the summary, the approval capture and the demo environment, and the "
      "app release legs gate on the trusted caller event")
PY
else
    # PyYAML is unavailable, so the gate evaluation, the matrix, the
    # negative controls and the live-shell evidence run cannot execute.
    # A degraded textual verdict must never stand in for them: a run
    # whose validator could not execute is a failure, not a pass with
    # commentary. Skip loudly and let the caller decide whether a skip
    # is acceptable in this environment.
    echo "skip: PyYAML is unavailable; the release-summary gate checks cannot run" >&2
    exit 77
fi
