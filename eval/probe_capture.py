"""Run the approval capture against the live planes, and nothing else.

A release reaches its approval capture only after validation, the image
build, the staging deploy and the release evaluation, about 25 minutes. The
capture itself takes a minute. This probe runs it alone, on both planes, so
a refusal on the real targets shows in minutes. It prints each plane's
outcome as a stable code and the place in eval/ it was raised, never an
observed value, and writes nothing.

With --candidate (a release's evidence/candidate.json), it also validates
the whole baseline document the approval capture would store.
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
            if error.keys:
                print(f"capture probe: {name}: keys {error.keys}")
        except (KeyError, TypeError, ValueError, AttributeError, OSError) as error:
            # An unexpected response shape; only the type and the place.
            failed = True
            print(f"capture probe: {name}: failed {type(error).__name__}")
            print(f"capture probe: {name}: raised at {raised_at(error)}")
    if failed or args.candidate is None:
        return 1 if failed else 0
    document = {
        "schema": "DependencyBaselineV1",
        "candidate": json.loads(args.candidate.read_text()),
        "captured_at": datetime.now(UTC).isoformat(),
        "planes": planes,
    }
    try:
        baseline.validate_baseline(document)
    except baseline.BaselineError as error:
        print(f"capture probe: baseline: rejected {error}")
        print(f"capture probe: baseline: raised at {raised_at(error)}")
        return 1
    print("capture probe: baseline: valid")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
