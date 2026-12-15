"""Run the approval capture against the live planes, and nothing else.

A release reaches its approval capture only after validation, the image
build, the staging deploy and the release evaluation, about 25 minutes. The
capture itself takes a minute. This probe runs it alone, on both planes, so
a refusal on the real targets shows in minutes. It prints each plane's
outcome as a stable code and the place in eval/ it was raised, never an
observed value, and writes nothing.

With --candidate (a release's evidence/candidate.json), it also runs every
validation the approval capture applies to the captured data, step by step,
and prints all schema mismatches (key names only) instead of the first.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import capture_targets
import dependency_baseline as baseline
import promote
from promote import raised_at


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate", type=Path)
    args = parser.parse_args(argv)
    targets = capture_targets.targets_from_env()
    capture = baseline.AzureCapture(
        baseline.Deadline(time.monotonic() + 15 * 60)
    ).capture
    planes: dict[str, Any] = {}
    failed = False
    for name in ("staging", "production"):
        try:
            planes[name] = capture(targets[name])
            print(f"capture probe: {name}: captured")
        except baseline.BaselineError as error:
            failed = True
            print(f"capture probe: {name}: rejected {error}")
            print(f"capture probe: {name}: raised at {raised_at(error)}")
            if error.detail:
                print(f"capture probe: {name}: {error.detail}")
        except (KeyError, TypeError, ValueError, AttributeError, OSError) as error:
            # An unexpected response shape; only the type and the place.
            failed = True
            print(f"capture probe: {name}: failed {type(error).__name__}")
            print(f"capture probe: {name}: raised at {raised_at(error)}")
    if args.candidate is None:
        print("capture probe: validation: skipped, no candidate.json given")
        return 1 if failed else 0
    candidate = json.loads(args.candidate.read_text())
    document = {
        "schema": "DependencyBaselineV1",
        "candidate": candidate,
        "captured_at": datetime.now(UTC).isoformat(),
        "planes": planes,
    }
    problems = validate_everything(document, candidate)
    print(
        "capture probe: validation: not covered here: the release envelope "
        "(validate_originals), the source proof (a GitHub API read) and the "
        "release policy claim"
    )
    if problems or failed:
        return 1
    print("capture probe: validation: valid")
    return 0


def validate_everything(document: dict[str, Any], candidate: dict[str, Any]) -> int:
    """Run every validation the approval capture applies, collecting mismatches.

    The steps are the validation's own functions; the real validation stops at
    the first refusal, this one carries on and prints each: the step, the
    validating functions, and key names only.
    """
    steps: list[tuple[str, Any]] = [
        ("candidate", lambda: baseline.validate_candidate(candidate))
    ]
    for name, plane in document["planes"].items():
        for step, function in baseline.PLANE_STEPS:
            steps.append((f"{name}.{step}", lambda f=function, p=plane: f(p)))
    problems = 0
    with baseline.collecting() as found:
        for name, run in steps:
            before = len(found)
            try:
                run()
            except baseline.BaselineError as error:
                problems += 1
                print(f"capture probe: validation: {name}: rejected {error}")
                print(
                    f"capture probe: validation: {name}: raised at {raised_at(error)}"
                )
                if error.detail:
                    print(f"capture probe: validation: {name}: {error.detail}")
            except (KeyError, TypeError, ValueError, AttributeError) as error:
                problems += 1
                print(
                    f"capture probe: validation: {name}: failed {type(error).__name__}"
                )
                print(
                    f"capture probe: validation: {name}: raised at {raised_at(error)}"
                )
            for record in found[before:]:
                problems += 1
                print(f"capture probe: schema: {name}: {describe(record)}")
    # The whole of it, as the approval capture runs it: the first refusal.
    if len(document["planes"]) == 2:
        try:
            promote.bind_candidate(document, candidate)
        except baseline.BaselineError as error:
            problems += 1
            print(f"capture probe: bind_candidate: rejected {error}")
            print(f"capture probe: bind_candidate: raised at {raised_at(error)}")
            if error.detail:
                print(f"capture probe: bind_candidate: {error.detail}")
    return problems


def describe(record: dict[str, Any]) -> str:
    where = " <- ".join(reversed(record["where"]))
    if record["not_an_object"]:
        return f"not an object, at {where}"
    return (
        f"unexpected [{','.join(record['unexpected'])}]; "
        f"missing [{','.join(record['missing'])}], at {where}"
    )


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
