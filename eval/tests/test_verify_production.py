"""scripts/verify-production-release.sh against a stub az and curl: read-only proof."""

import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts/verify-production-release.sh"
APPROVED = "registry.invalid/app@sha256:" + "a" * 64
OTHER = "registry.invalid/app@sha256:" + "b" * 64

AZ = r"""#!/bin/bash
echo "$*" >> "$LOG"
case "$*" in
  *"revision list"*) cat "$REVISIONS" ;;
  *"template.containers[0].image"*) printf '%s\n' "$TEMPLATE" ;;
  *"ingress.fqdn"*) echo fixture.invalid ;;
  *) echo "unexpected az call: $*" >&2; exit 90 ;;
esac
"""
CURL = r"""#!/bin/bash
echo "curl $*" >> "$LOG"
case "$*" in
  *"/health"*) [ "$HEALTH" != timeout ] || exit 28; printf '%s' "$HEALTH" ;;
  *) ;;
esac
"""


def run(tmp_path, revisions, template=APPROVED, health="200", image=APPROVED):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for name, body in (("az", AZ), ("curl", CURL), ("sleep", "#!/bin/bash\n")):
        (bindir / name).write_text(body)
        (bindir / name).chmod(0o755)
    (tmp_path / "revisions.json").write_text(json.dumps(revisions))
    (tmp_path / "candidate.json").write_text(json.dumps({"image": image}))
    log = tmp_path / "log"
    log.write_text("")
    result = subprocess.run(
        [str(SCRIPT), str(tmp_path / "candidate.json"), "fixture"],
        env={
            "PATH": f"{bindir}:{os.environ['PATH']}",
            "LOG": str(log),
            "REVISIONS": str(tmp_path / "revisions.json"),
            "TEMPLATE": template,
            "HEALTH": health,
        },
        capture_output=True,
        text=True,
        check=False,
    )
    return result, log.read_text()


def revision(image=APPROVED, weight=100, state="Running"):
    return {"image": image, "weight": weight, "state": state}


def test_proven_when_the_active_revision_runs_the_approved_image(tmp_path):
    result, log = run(tmp_path, [revision()])
    assert result.returncode == 0, result.stderr
    assert "/health answers 200" in result.stdout
    assert APPROVED not in result.stdout + result.stderr
    # Read-only: az is only asked to list and show, never to change anything.
    az_calls = [line for line in log.splitlines() if not line.startswith("curl")]
    assert az_calls
    assert all(("revision list" in c) or (" show " in f" {c} ") for c in az_calls)


def test_a_traffic_revision_on_another_image_fails(tmp_path):
    result, _ = run(tmp_path, [revision(), revision(image=OTHER, weight=10)])
    assert result.returncode == 1
    assert "other than the approved one" in result.stderr


def test_no_active_revision_fails(tmp_path):
    result, _ = run(tmp_path, [])
    assert result.returncode == 1
    assert "no active revision" in result.stderr


def test_a_revision_that_is_not_running_fails(tmp_path):
    result, _ = run(tmp_path, [revision(state="Degraded")])
    assert result.returncode == 1


def test_a_template_naming_another_image_fails(tmp_path):
    result, _ = run(tmp_path, [revision()], template=OTHER)
    assert result.returncode == 1


def test_a_health_that_never_answers_fails_after_every_try(tmp_path):
    result, log = run(tmp_path, [revision()], health="timeout")
    assert result.returncode == 1
    assert log.count("curl") == 30


@pytest.mark.parametrize("image", ["", "registry.invalid/app:latest"])
def test_a_candidate_without_a_pinned_image_fails(tmp_path, image):
    result, _ = run(tmp_path, [revision()], image=image)
    assert result.returncode == 1


def test_the_workflow_step_fails_when_the_script_fails():
    """The step pipes through tee, so without pipefail a FAIL would pass green."""
    text = (ROOT / ".github/workflows/verify-production.yml").read_text()
    step = text.split("      - name: Production runs the approved image", 1)[1]
    step = step.split("      - name:", 1)[0]
    assert "set -o pipefail" in step
    assert "| tee" in step


def test_a_not_running_failure_names_the_states(tmp_path):
    result, _ = run(tmp_path, [revision(state="Degraded")])
    assert "states: Degraded" in result.stderr
