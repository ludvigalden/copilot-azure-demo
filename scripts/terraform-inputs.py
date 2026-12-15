"""The one definition of what infra/terraform/main is planned with.

Every plan and apply of the main root takes its inputs from here: the
staging and production jobs of the Infra workflow, the scheduled drift
plan and any run from a workstation. A workflow passes its whole
variable context as JSON and the few secrets by name; this script picks
what the plane needs, refuses a plane that is not fully configured, and
writes the Terraform variables and the backend settings.

    terraform-inputs.py staging|production [--vars FILE] [--github-env FILE]
        [--summary FILE] [--print]

--vars reads the variables as a JSON object of name -> value (the
workflow's ${{ toJSON(vars) }}) or as `gh variable list --json name,value`
output; without it they come from GITHUB_VARS. Secrets are read from
the environment by name. --github-env appends NAME=value lines for the
following steps, --summary appends a table of the inputs with secrets
masked, and --print writes `export NAME=value` lines for a shell.

Staging reads the staging environment's own variables. Production reads
the repository's PRODUCTION_* variables, so a job that plans production
before the demo environment's approval sees the same values the
approved apply is checked against. The state account, its resource
group and the deployment identity are shared by both planes and keep
their unprefixed names; production may override them with a PRODUCTION_
variable.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Input:
    """One Terraform input: where its value comes from in each plane."""

    name: str  # TF_VAR_<name>, or the backend setting's environment name
    staging: str | None  # variable or secret name; None: fixed empty
    production: str | None
    default: str = ""
    required: tuple[str, ...] = ()  # planes that must set it
    secret: bool = False
    kind: str = "text"  # text, list (a JSON list of strings), uuid


# Shared by both planes: production reads PRODUCTION_<name> first.
SHARED = {"TFSTATE_RESOURCE_GROUP", "TFSTATE_STORAGE_ACCOUNT", "CD_PRINCIPAL_OBJECT_ID"}

BACKEND = (
    Input(
        "TFSTATE_RESOURCE_GROUP",
        "TFSTATE_RESOURCE_GROUP",
        "TFSTATE_RESOURCE_GROUP",
        required=("staging", "production"),
    ),
    Input(
        "TFSTATE_STORAGE_ACCOUNT",
        "TFSTATE_STORAGE_ACCOUNT",
        "TFSTATE_STORAGE_ACCOUNT",
        required=("staging", "production"),
    ),
    # Staging must name its own state key: the default is production's.
    Input(
        "TFSTATE_KEY",
        "TFSTATE_KEY",
        "PRODUCTION_TFSTATE_KEY",
        default="main.tfstate",
        required=("staging",),
    ),
)

VARIABLES = (
    Input(
        "prefix",
        "NAME_PREFIX",
        "PRODUCTION_NAME_PREFIX",
        required=("staging", "production"),
    ),
    # Production owns the shared services; staging consumes them.
    Input("shared_prefix", "SHARED_PREFIX", None, required=("staging",)),
    Input("index_name", "INDEX_NAME", "PRODUCTION_INDEX_NAME", default="kb"),
    Input(
        "chat_deployment_name",
        "CHAT_DEPLOYMENT_NAME",
        "PRODUCTION_CHAT_DEPLOYMENT_NAME",
        default="chat",
    ),
    Input(
        "embedding_deployment_name",
        "EMBEDDING_DEPLOYMENT_NAME",
        "PRODUCTION_EMBEDDING_DEPLOYMENT_NAME",
        default="embedding",
    ),
    Input(
        "cd_principal_object_id",
        "CD_PRINCIPAL_OBJECT_ID",
        "CD_PRINCIPAL_OBJECT_ID",
        required=("staging", "production"),
        kind="uuid",
    ),
    Input(
        "owner_principal_object_id",
        "OWNER_PRINCIPAL_OBJECT_ID",
        "PRODUCTION_OWNER_PRINCIPAL_OBJECT_ID",
        kind="uuid",
    ),
    # The local loop's principal is a staging grant only.
    Input("act_principal_object_id", "ACT_PRINCIPAL_OBJECT_ID", None, kind="uuid"),
    # Production's app registration carries staging's host: without it an
    # apply removes the staging site from the redirect addresses.
    Input(
        "extra_redirect_uris",
        "EXTRA_REDIRECT_URIS",
        "PRODUCTION_EXTRA_REDIRECT_URIS",
        default="[]",
        required=("production",),
        kind="list",
    ),
    # Empty, the custom-domain resources drop out of the plan; production
    # must always bind it.
    Input(
        "public_hostname",
        None,
        "PRODUCTION_PUBLIC_HOSTNAME",
        required=("production",),
        secret=True,
    ),
    Input("shared_ai_account_key", "SHARED_AI_ACCOUNT_KEY", None, secret=True),
)

PLANES = ("staging", "production")
UUID = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


class InputError(Exception):
    pass


def load_vars(text: str) -> dict[str, str]:
    """A JSON object of name -> value, or gh's [{name, value}] list."""
    if not text.strip():
        return {}
    data = json.loads(text)
    if isinstance(data, list):
        data = {item["name"]: item["value"] for item in data}
    if not isinstance(data, dict) or not all(
        isinstance(k, str) and isinstance(v, str) for k, v in data.items()
    ):
        raise InputError("the variables are not a JSON object of strings")
    return data


def source(item: Input, plane: str) -> str | None:
    return item.staging if plane == "staging" else item.production


def lookup(
    item: Input, plane: str, variables: dict[str, str], env: dict[str, str]
) -> str:
    name = source(item, plane)
    if name is None:
        return ""
    store = env if item.secret else variables
    if plane == "production" and name in SHARED:
        # A production override of a shared value, else the shared one.
        return store.get("PRODUCTION_" + name, "") or store.get(name, "")
    return store.get(name, "")


def resolve(
    plane: str, variables: dict[str, str], env: dict[str, str]
) -> dict[str, dict[str, str]]:
    """Return {"backend": {...}, "variables": {...}} or raise with every gap."""
    if plane not in PLANES:
        raise InputError(f"unknown plane {plane!r}")
    problems = []
    result: dict[str, dict[str, str]] = {"backend": {}, "variables": {}}
    for group, items in (("backend", BACKEND), ("variables", VARIABLES)):
        for item in items:
            value = lookup(item, plane, variables, env)
            name = source(item, plane)
            if not value:
                if plane in item.required:
                    kind = "secret" if item.secret else "variable"
                    problems.append(
                        f"{plane} needs the {kind} {name} (Terraform {item.name})"
                    )
                value = item.default
            if value and item.kind == "uuid" and not UUID.fullmatch(value):
                problems.append(f"{name} is not an object ID")
            if item.kind == "list":
                try:
                    parsed = json.loads(value)
                except json.JSONDecodeError:
                    parsed = None
                if not isinstance(parsed, list) or not all(
                    isinstance(v, str) for v in parsed
                ):
                    problems.append(f"{name} is not a JSON list of strings")
                elif plane in item.required and not parsed:
                    problems.append(
                        f"{plane} needs {name} to name at least one address"
                    )
            result[group][item.name] = value
    if plane == "staging":
        if result["backend"]["TFSTATE_KEY"] == "main.tfstate":
            problems.append(
                "staging's TFSTATE_KEY must differ from production's main.tfstate"
            )
        if result["variables"]["shared_prefix"] == result["variables"]["prefix"]:
            problems.append(
                "staging's SHARED_PREFIX must name production, not staging itself"
            )
    if problems:
        raise InputError("; ".join(problems))
    return result


def environment_lines(resolved: dict[str, dict[str, str]]) -> list[tuple[str, str]]:
    lines = list(resolved["backend"].items())
    lines += [("TF_VAR_" + k, v) for k, v in resolved["variables"].items()]
    return lines


def summary(plane: str, resolved: dict[str, dict[str, str]]) -> str:
    secret = {item.name for item in VARIABLES if item.secret}
    rows = [f"### Terraform inputs: {plane}", "", "| Input | Value |", "|---|---|"]
    for key, value in environment_lines(resolved):
        bare = key.removeprefix("TF_VAR_")
        shown = (
            ("set" if value else "empty") if bare in secret else (value or "(empty)")
        )
        rows.append(f"| `{key}` | `{shown}` |")
    return "\n".join(rows) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("plane", choices=PLANES)
    parser.add_argument("--vars", type=Path)
    parser.add_argument("--github-env", type=Path)
    parser.add_argument("--summary", type=Path)
    parser.add_argument("--print", action="store_true", dest="print_exports")
    args = parser.parse_args()
    try:
        text = args.vars.read_text() if args.vars else os.environ.get("GITHUB_VARS", "")
        resolved = resolve(args.plane, load_vars(text), dict(os.environ))
    except (InputError, json.JSONDecodeError, KeyError, OSError) as error:
        print(f"terraform inputs: {error}", file=sys.stderr)
        return 1
    lines = environment_lines(resolved)
    for _, value in lines:
        if "\n" in value or "\r" in value:
            print("terraform inputs: a value spans lines", file=sys.stderr)
            return 1
    if args.github_env:
        with args.github_env.open("a") as handle:
            handle.writelines(f"{k}={v}\n" for k, v in lines)
    if args.summary:
        with args.summary.open("a") as handle:
            handle.write(summary(args.plane, resolved))
    if args.print_exports:
        print("\n".join(f"export {k}={shlex.quote(v)}" for k, v in lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
