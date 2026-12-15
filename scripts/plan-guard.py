"""Stop a Terraform plan whose risky changes nobody named as expected.

    terraform show -json tfplan > plan.json
    plan-guard.py plan.json [--expected "update azuread_application.api[0]; ..."]
        [--require-state] [--summary FILE] [--output FILE]

A change is risky when it
  - deletes, replaces or forgets a resource;
  - touches access: any change to a role definition, a role assignment,
    an app role assignment, a delegated permission grant, an application owner or a
    federated identity credential;
  - changes an identity in place: an application, a service principal,
    a managed identity, or an identity block of any resource;
  - changes redirect addresses (any redirect_uris attribute); or
  - changes a sensitive attribute in place (a secret).

Each risky change must be named in --expected as "ACTION ADDRESS"
(ACTION is create, update, delete, replace or forget), separated by
semicolons or newlines; an expectation that matches no change in the
plan also stops, so a stale one cannot wave a later change through.
--require-state stops a plan whose prior state is empty, the sign of a
wrong backend that would create everything again.

Exit 0: the plan may be applied (--output gets changes=true|false).
Exit 1: stop. Exit 2: the plan could not be read.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ACCESS_TYPES = {
    "azurerm_role_definition",
    "azurerm_role_assignment",
    "azuread_app_role_assignment",
    "azuread_service_principal_delegated_permission_grant",
    "azuread_application_owner",
    "azuread_application_federated_identity_credential",
    "azuread_application_password",
    "azuread_application_certificate",
    "azuread_service_principal_password",
    "azuread_service_principal_certificate",
}
IDENTITY_TYPES = {
    "azuread_application",
    "azuread_application_registration",
    "azuread_service_principal",
    "azurerm_user_assigned_identity",
}
ACTIONS = ("create", "update", "delete", "replace", "forget")


@dataclass
class Change:
    address: str
    type: str
    action: str
    reasons: list[str] = field(default_factory=list)


def action_of(actions: list[str]) -> str | None:
    """Collapse Terraform's action list; None for no change."""
    if actions in (["no-op"], ["read"]):
        return None
    if sorted(actions) == ["create", "delete"]:
        return "replace"
    if len(actions) == 1 and actions[0] in ACTIONS:
        return actions[0]
    return "unknown:" + ",".join(actions)


def changed_paths(
    before: Any, after: Any, unknown: Any, path: tuple = ()
) -> list[tuple]:
    """Leaf paths whose value differs or becomes unknown at apply."""
    if unknown is True:
        return [path]
    if isinstance(before, dict) and isinstance(after, dict):
        paths = []
        for key in sorted(set(before) | set(after)):
            sub_unknown = unknown.get(key) if isinstance(unknown, dict) else None
            paths += changed_paths(
                before.get(key), after.get(key), sub_unknown, path + (key,)
            )
        return paths
    if (
        isinstance(before, list)
        and isinstance(after, list)
        and len(before) == len(after)
    ):
        paths = []
        for index, (b, a) in enumerate(zip(before, after, strict=True)):
            sub_unknown = (
                unknown[index]
                if isinstance(unknown, list) and index < len(unknown)
                else None
            )
            paths += changed_paths(b, a, sub_unknown, path + (index,))
        return paths
    if isinstance(unknown, (dict, list)) and unknown and before is None:
        return [path]
    return [] if before == after else [path]


def marked(mask: Any, path: tuple) -> bool:
    """Whether Terraform's sensitivity mask covers the path or an ancestor."""
    node = mask
    for key in path:
        if node is True:
            return True
        if isinstance(node, dict):
            node = node.get(key)
        elif isinstance(node, list) and isinstance(key, int) and key < len(node):
            node = node[key]
        else:
            return False
    return node is True


def classify(resource: dict[str, Any]) -> Change | None:
    change = resource.get("change") or {}
    action = action_of(change.get("actions") or [])
    if action is None:
        return None
    item = Change(resource["address"], resource.get("type", ""), action)
    if action in ("delete", "replace", "forget") or action.startswith("unknown:"):
        item.reasons.append({"replace": "replacement"}.get(action, "deletion"))
    if item.type in ACCESS_TYPES:
        item.reasons.append("access")
    if action == "update":
        paths = changed_paths(
            change.get("before"), change.get("after"), change.get("after_unknown")
        )
        names = {str(part) for p in paths for part in p}
        if item.type in IDENTITY_TYPES or "identity" in names:
            item.reasons.append("identity")
        if any("redirect_uris" in str(part) for p in paths for part in p):
            item.reasons.append("redirect addresses")
        if any(
            marked(change.get("before_sensitive"), p)
            or marked(change.get("after_sensitive"), p)
            for p in paths
        ):
            item.reasons.append("secret")
    return item


def parse_expected(text: str) -> set[tuple[str, str]]:
    expected = set()
    for entry in re.split(r"[;\n]", text or ""):
        entry = entry.strip()
        if not entry:
            continue
        parts = entry.split(None, 1)
        if len(parts) != 2 or parts[0] not in ACTIONS:
            raise ValueError(
                f"expected change {entry!r} is not 'ACTION ADDRESS' ({', '.join(ACTIONS)})"
            )
        expected.add((parts[0], parts[1].strip()))
    return expected


def judge(
    plan: dict[str, Any], expected: set[tuple[str, str]], require_state: bool
) -> dict[str, Any]:
    changes = [
        c for c in map(classify, plan.get("resource_changes") or []) if c is not None
    ]
    outputs = [
        name
        for name, output in (plan.get("output_changes") or {}).items()
        if (output.get("actions") or ["no-op"]) != ["no-op"]
    ]
    stops = []
    used = set()
    for item in changes:
        if not item.reasons:
            continue
        key = (item.action, item.address)
        if key in expected:
            used.add(key)
        else:
            stops.append(f"{item.action} {item.address}: {', '.join(item.reasons)}")
    for key in sorted(expected - used):
        stops.append(f"expected {key[0]} {key[1]} is not a risky change in this plan")
    prior = ((plan.get("prior_state") or {}).get("values") or {}).get(
        "root_module"
    ) or {}
    if require_state and not prior.get("resources") and not prior.get("child_modules"):
        stops.append(
            "the prior state is empty: a wrong backend would create everything again"
        )
    return {
        "changes": changes,
        "outputs": outputs,
        "stops": stops,
        "has_changes": bool(changes or outputs),
    }


def report(verdict: dict[str, Any], label: str) -> str:
    lines = [f"### Plan guard: {label}", ""]
    changes = verdict["changes"]
    if not changes and not verdict["outputs"]:
        lines.append("No changes.")
    if changes:
        lines += ["| Action | Address | Needs naming |", "|---|---|---|"]
        for item in changes:
            lines.append(
                f"| {item.action} | `{item.address}` | {', '.join(item.reasons) or '-'} |"
            )
        lines.append("")
    if verdict["outputs"]:
        lines.append(
            "Outputs change: " + ", ".join(f"`{o}`" for o in verdict["outputs"])
        )
        lines.append("")
    if verdict["stops"]:
        lines.append("**Stopped.** Name each risky change as expected to apply it:")
        lines += [f"- {stop}" for stop in verdict["stops"]]
    elif verdict["has_changes"]:
        lines.append("**Passed:** no risky change, or each one named as expected.")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("plan", type=Path, help="terraform show -json output")
    parser.add_argument("--expected", default="")
    parser.add_argument("--require-state", action="store_true")
    parser.add_argument("--label", default="plan")
    parser.add_argument("--summary", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        plan = json.loads(args.plan.read_text())
        expected = parse_expected(args.expected)
        verdict = judge(plan, expected, args.require_state)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"plan guard: {error}", file=sys.stderr)
        return 2
    text = report(verdict, args.label)
    print(text, end="")
    if args.summary:
        with args.summary.open("a") as handle:
            handle.write(text)
    if args.output:
        with args.output.open("a") as handle:
            handle.write(f"changes={'true' if verdict['has_changes'] else 'false'}\n")
            handle.write(f"passed={'false' if verdict['stops'] else 'true'}\n")
    return 1 if verdict["stops"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
