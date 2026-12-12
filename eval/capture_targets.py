"""The two planes' capture targets, built from the release job's environment.

The approval capture and the capture probe both read them here, so the
probe observes exactly what a release's approval capture would.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any


def targets_from_env(env: dict[str, str] | None = None) -> dict[str, Any]:
    env = dict(os.environ) if env is None else env
    root = "/subscriptions/" + env["SUBSCRIPTION"] + "/resourceGroups/"
    targets: dict[str, Any] = {}
    for plane in ("staging", "production"):
        prefix = env.get(plane.upper() + "_PREFIX", "")
        if not prefix:
            raise SystemExit("explicit target prefix required")
        # Terraform names the search service '<prefix>-srch'. A shared run
        # consumes the owner's search service and AI account rather than
        # owning them, so the dependency owner is the shared prefix for the
        # staging plane and the plane prefix for the production owner; the
        # coalesce mirrors the declared state.
        owner = (env.get("SHARED_PREFIX") or prefix) if plane == "staging" else prefix
        targets[plane] = {
            "tenant_id": env["TENANT"],
            "subscription_id": env["SUBSCRIPTION"],
            "app_resource_id": (
                root + prefix + "-rg/providers/Microsoft.App/containerApps/"
                f"{prefix}-app"
            ),
            "search_resource_id": (
                root + owner + "-rg/providers/Microsoft.Search/searchServices/"
                f"{owner}-srch"
            ),
            "ai_resource_id": (
                root + owner + "-rg/providers/Microsoft.CognitiveServices/accounts/"
                f"{owner}-ai"
            ),
            "tickets_resource_id": env[plane.upper() + "_TICKETS_RESOURCE_ID"],
            "index_name": env[plane.upper() + "_INDEX"],
            "chat_deployment": env[plane.upper() + "_CHAT"],
            "embedding_deployment": env[plane.upper() + "_EMBEDDING"],
        }
    return targets


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: capture_targets.py OUTPUT", file=sys.stderr)
        return 2
    Path(argv[0]).write_text(json.dumps(targets_from_env()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
