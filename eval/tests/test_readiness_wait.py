"""The readiness waits retry a failed or timed-out curl instead of ending the step.

Both workflows run their step under ``bash -e``; a bare failing ``curl`` in a
command substitution used to end the step on the first slow answer.
"""

import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WAITS = [
    ("release-candidate.yml", "Wait for the approved image to answer /health"),
    ("app.yml", "Wait for the new image to answer /health"),
]


def step_script(workflow, name):
    text = (ROOT / ".github/workflows" / workflow).read_text()
    block = text.split(f"      - name: {name}\n", 1)[1].split("\n      - ", 1)[0]
    body = block.split("        run: |\n", 1)[1]
    return "\n".join(line[10:] for line in body.splitlines())


def run_wait(tmp_path, workflow, name, answers):
    """Run the step with stub az/curl/sleep; ``answers`` is one entry per curl call.

    An entry is an HTTP status to print, or ``"timeout"`` for curl's exit 28.
    The last entry repeats.
    """
    calls = tmp_path / "calls"
    calls.write_text("")
    answers_file = tmp_path / "answers"
    answers_file.write_text("\n".join(answers) + "\n")
    stubs = (
        'az() { printf "fixture.invalid\\n"; }\n'
        "sleep() { return 0; }\n"
        "curl() {\n"
        '  n=$(wc -l < "$CALLS"); echo x >> "$CALLS"\n'
        '  total=$(wc -l < "$ANSWERS")\n'
        '  [ "$n" -lt "$total" ] || n=$((total - 1))\n'
        '  a=$(sed -n "$((n + 1))p" "$ANSWERS")\n'
        '  [ "$a" != timeout ] || return 28\n'
        '  printf "%s" "$a"\n'
        "}\n"
    )
    result = subprocess.run(
        ["/bin/bash", "-e", "-c", stubs + step_script(workflow, name)],
        cwd=tmp_path,
        env={
            "PATH": "/usr/bin:/bin",
            "CALLS": str(calls),
            "ANSWERS": str(answers_file),
            "PRODUCTION_PREFIX": "fixture",
            "NAME_PREFIX": "fixture",
            "GITHUB_OUTPUT": str(tmp_path / "out"),
        },
        capture_output=True,
        check=False,
    )
    return result.returncode, len(calls.read_text().splitlines())


@pytest.mark.parametrize(("workflow", "name"), WAITS)
def test_a_timed_out_call_is_tried_again(tmp_path, workflow, name):
    rc, calls = run_wait(tmp_path, workflow, name, ["timeout", "timeout", "503", "200"])
    assert rc == 0
    assert calls == 4


@pytest.mark.parametrize(("workflow", "name"), WAITS)
def test_a_wait_that_never_answers_fails_after_every_try(tmp_path, workflow, name):
    rc, calls = run_wait(tmp_path, workflow, name, ["timeout"])
    assert rc == 1
    assert calls == 30


@pytest.mark.parametrize(("workflow", "name"), WAITS)
def test_every_call_is_bounded(workflow, name):
    assert "--max-time" in step_script(workflow, name)
