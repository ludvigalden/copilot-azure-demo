"""Project the OpenAPI 3.0 contract onto the Swagger 2.0 connector definition.

Power Platform custom connectors read Swagger 2.0. This script derives the
connector's ``openapidefinition`` from ``contracts/openapi/openapi.yaml``
with the same shape the Microsoft OpenAPI dev tool (``hidi transform -v
2.0``) produced for this contract before the API left .NET: the same key
order, ``x-nullable`` for nullable typed properties, body parameters named
``body``, shared parameters under ``parameters``, operation-level
``security: []`` dropped, and ``oneOf`` (which Swagger 2.0 cannot express)
reduced to its description. The connector host and scheme are set the way
the old ``jq`` step set them.

Operations that answer only with ``text/event-stream`` (the chat stream)
are left out: a connector action cannot consume a stream. Schemas that
only those operations reach are left out with them.

Run from the repository root, in the API project's development
environment, which locks PyYAML (``contracts/openapi/generate.sh`` does):

    uv run --locked --project services/api python \
        contracts/openapi/to_swagger2.py contracts/openapi/openapi.yaml OUT.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import yaml

HOST = "@environmentVariables('itsup_ApiHost')"

# Swagger 2.0 key order per schema, as the earlier hidi output wrote it.
SCHEMA_ORDER = (
    "$ref",
    "type",
    "description",
    "format",
    "required",
    "enum",
    "items",
    "allOf",
    "properties",
    "minimum",
    "maximum",
    "minLength",
    "maxLength",
    "pattern",
    "minItems",
    "maxItems",
    "default",
    "x-nullable",
)


def ref(value: str) -> str:
    """Rewrite an OpenAPI 3 component reference to its Swagger 2.0 place."""
    return value.replace("#/components/schemas/", "#/definitions/").replace(
        "#/components/parameters/", "#/parameters/"
    )


def schema(node: dict[str, Any]) -> dict[str, Any]:
    """Convert one schema object, recursively, in Swagger 2.0 key order."""
    if "$ref" in node:
        return {"$ref": ref(node["$ref"])}
    converted: dict[str, Any] = {}
    for key, value in node.items():
        if key == "nullable":
            if value and "type" in node:
                converted["x-nullable"] = True
        elif key == "items":
            converted["items"] = schema(value)
        elif key == "allOf":
            converted["allOf"] = [schema(item) for item in value]
        elif key == "properties":
            converted["properties"] = {
                name: schema(prop) for name, prop in value.items()
            }
        elif key in ("oneOf", "anyOf", "discriminator"):
            continue
        else:
            converted[key] = value
    return ordered(converted, SCHEMA_ORDER)


def ordered(node: dict[str, Any], order: tuple[str, ...]) -> dict[str, Any]:
    """Known keys in the given order, then extensions in source order."""
    known = {key: node[key] for key in order if key in node}
    rest = {key: value for key, value in node.items() if key not in known}
    return {**known, **rest}


def parameter(node: dict[str, Any]) -> dict[str, Any]:
    """Convert a non-body parameter: its schema's fields move inline."""
    if "$ref" in node:
        return {"$ref": ref(node["$ref"])}
    converted: dict[str, Any] = {"in": node["in"], "name": node["name"]}
    if "description" in node:
        converted["description"] = node["description"]
    if node.get("required"):
        converted["required"] = True
    for key, value in schema(node.get("schema", {})).items():
        if key != "description":
            converted[key] = value
    for key, value in node.items():
        if key.startswith("x-"):
            converted[key] = value
    return converted


def operation(node: dict[str, Any]) -> dict[str, Any]:
    """Convert one operation in the earlier hidi key order."""
    converted: dict[str, Any] = {}
    for key in ("tags", "summary", "description", "operationId"):
        if key in node:
            converted[key] = node[key]
    body = node.get("requestBody")
    if body:
        converted["consumes"] = list(body["content"])
    produces: list[str] = []
    for response in node.get("responses", {}).values():
        for media in response.get("content", {}):
            if media not in produces:
                produces.append(media)
    if produces:
        converted["produces"] = produces
    parameters = [parameter(item) for item in node.get("parameters", [])]
    if body:
        media = next(iter(body["content"].values()))
        parameters.append(
            {
                "in": "body",
                "name": "body",
                "required": bool(body.get("required")),
                "schema": schema(media["schema"]),
            }
        )
    if parameters:
        converted["parameters"] = parameters
    responses: dict[str, Any] = {}
    for status, response in node.get("responses", {}).items():
        out: dict[str, Any] = {"description": response["description"]}
        content = response.get("content")
        if content:
            out["schema"] = schema(next(iter(content.values()))["schema"])
        responses[status] = out
    converted["responses"] = responses
    if node.get("security"):
        converted["security"] = node["security"]
    for key, value in node.items():
        if key.startswith("x-"):
            converted[key] = value
    return converted


def security_scheme(node: dict[str, Any]) -> dict[str, Any]:
    """Convert the OAuth 2.0 authorization-code scheme."""
    flow = node["flows"]["authorizationCode"]
    converted = {
        "type": "oauth2",
        "flow": "accessCode",
        "authorizationUrl": flow["authorizationUrl"],
        "tokenUrl": flow["tokenUrl"],
        "scopes": flow["scopes"],
    }
    if "description" in node:
        converted["description"] = node["description"]
    return converted


def streams_only(node: dict[str, Any]) -> bool:
    """True when every content type the operation answers with is a stream."""
    types = {
        media
        for response in node.get("responses", {}).values()
        for media in response.get("content", {})
    }
    return bool(types) and types <= {"text/event-stream"}


def references(node: Any) -> set[str]:
    """The schema names a node refers to, directly."""
    if isinstance(node, dict):
        found = set()
        for key, value in node.items():
            if key == "$ref" and isinstance(value, str):
                found.add(value.rsplit("/", 1)[-1])
            else:
                found |= references(value)
        return found
    if isinstance(node, list):
        return set().union(*(references(item) for item in node)) if node else set()
    return set()


def reachable(roots: Any, schemas: dict[str, Any]) -> set[str]:
    """Every schema the roots reach, transitively."""
    seen: set[str] = set()
    pending = references(roots)
    while pending:
        name = pending.pop()
        if name in seen or name not in schemas:
            continue
        seen.add(name)
        pending |= references(schemas[name])
    return seen


def convert(document: dict[str, Any]) -> dict[str, Any]:
    """The whole Swagger 2.0 document, host and scheme included."""
    info = document["info"]
    paths = {
        path: {method: op for method, op in item.items() if not streams_only(op)}
        for path, item in document["paths"].items()
    }
    paths = {path: item for path, item in paths.items() if item}
    schemas = document["components"]["schemas"]
    kept = reachable([paths, document["components"].get("parameters", {})], schemas)
    out: dict[str, Any] = {
        "swagger": "2.0",
        "info": {
            key: info[key]
            for key in ("title", "description", "contact", "version")
            if key in info
        },
        "basePath": document["servers"][0]["url"],
        "paths": {
            path: {method: operation(op) for method, op in item.items()}
            for path, item in paths.items()
        },
        "definitions": {
            name: schema(node) for name, node in schemas.items() if name in kept
        },
    }
    shared = document["components"].get("parameters")
    if shared:
        out["parameters"] = {name: parameter(node) for name, node in shared.items()}
    out["securityDefinitions"] = {
        name: security_scheme(node)
        for name, node in document["components"]["securitySchemes"].items()
    }
    out["security"] = document["security"]
    out["tags"] = document["tags"]
    out["host"] = HOST
    out["schemes"] = ["https"]
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(f"usage: {argv[0]} OPENAPI_YAML OUT_JSON", file=sys.stderr)
        return 2
    document = yaml.safe_load(Path(argv[1]).read_text(encoding="utf-8"))
    text = json.dumps(convert(document), indent=2, ensure_ascii=False) + "\n"
    Path(argv[2]).write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
