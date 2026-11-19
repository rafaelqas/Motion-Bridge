"""Command parsing, validation and default filling for the versioned JSON contract."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

from .errors import MBError
from .jsonschema_lite import Issue, Validator
from .version import SCHEMA_MAJOR, SCHEMA_MINOR

SCHEMA_DIR = Path(__file__).resolve().parent / "schemas"

MAX_COMMAND_BYTES = 256 * 1024
"""Default maximum size of one serialized command (configurable per engine)."""

MAX_JSON_DEPTH = 24
MAX_REPORTED_ISSUES = 25

_SCHEMA_FILES = {
    "command": "command_v1.schema.json",
    "response": "response_v1.schema.json",
    "rig_profile": "rig_profile_v1.schema.json",
    "viseme_cues": "viseme_cues_v1.schema.json",
}

_VALUE_KEYWORDS = frozenset(
    {
        "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "enum", "const",
        "pattern", "minLength", "maxLength", "minItems", "maxItems", "uniqueItems", "finite",
    }
)

_validators: dict[str, Validator] = {}
_MISSING = object()


def load_schema(name: str) -> dict[str, Any]:
    """Return a deep copy of a bundled schema (``command``, ``response``, ``rig_profile``...)."""
    return copy.deepcopy(_validator(name).root)


def _validator(name: str) -> Validator:
    validator = _validators.get(name)
    if validator is None:
        try:
            filename = _SCHEMA_FILES[name]
        except KeyError as exc:
            raise ValueError(f"Unknown schema {name!r}") from exc
        with open(SCHEMA_DIR / filename, encoding="utf-8") as handle:
            validator = Validator(json.load(handle))
        _validators[name] = validator
    return validator


def schema_validator(name: str) -> Validator:
    return _validator(name)


# ---------------------------------------------------------------------------
# Strict JSON parsing
# ---------------------------------------------------------------------------

def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-finite number '{name}' is not allowed")


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate key '{key}'")
        result[key] = value
    return result


def _depth(value: Any, limit: int, level: int = 0) -> None:
    if level > limit:
        raise ValueError(f"nesting deeper than {limit} levels")
    if isinstance(value, dict):
        for item in value.values():
            _depth(item, limit, level + 1)
    elif isinstance(value, list):
        for item in value:
            _depth(item, limit, level + 1)


def parse_json_strict(text: str | bytes, max_bytes: int = MAX_COMMAND_BYTES) -> Any:
    """Parse UTF-8 JSON rejecting NaN/Infinity, duplicate keys, oversize and deep nesting."""
    if isinstance(text, (bytes, bytearray)):
        size = len(text)
        if size > max_bytes:
            raise MBError("INVALID_SCHEMA", f"Command is {size} bytes; the limit is {max_bytes}.",
                          {"reason": "payload_too_large", "limit_bytes": max_bytes, "size_bytes": size})
        try:
            text = bytes(text).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise MBError("INVALID_SCHEMA", "Command is not valid UTF-8.", {"reason": "encoding", "position": exc.start}) from exc
    else:
        size = len(text.encode("utf-8"))
        if size > max_bytes:
            raise MBError("INVALID_SCHEMA", f"Command is {size} bytes; the limit is {max_bytes}.",
                          {"reason": "payload_too_large", "limit_bytes": max_bytes, "size_bytes": size})
    try:
        value = json.loads(text, parse_constant=_reject_constant, object_pairs_hook=_no_duplicates)
        _depth(value, MAX_JSON_DEPTH)
    except json.JSONDecodeError as exc:
        raise MBError("INVALID_SCHEMA", f"Malformed JSON: {exc.msg} (line {exc.lineno}, column {exc.colno}).",
                      {"reason": "malformed_json", "line": exc.lineno, "column": exc.colno}) from exc
    except ValueError as exc:
        raise MBError("INVALID_SCHEMA", f"Rejected JSON: {exc}.", {"reason": "rejected_json"}) from exc
    return value


# ---------------------------------------------------------------------------
# Command validation
# ---------------------------------------------------------------------------

_VERSION_RE = re.compile(r"^([0-9]{1,3})\.([0-9]{1,3})$")


def _issues_details(issues: list[Issue]) -> dict[str, Any]:
    listed = [issue.to_dict() for issue in issues[:MAX_REPORTED_ISSUES]]
    return {"issues": listed, "issue_count": len(issues)}


def classify_issues(issues: list[Issue]) -> str:
    """INVALID_PARAMETER when every problem is a value/range problem, else INVALID_SCHEMA."""
    for issue in issues:
        if issue.path == "$.operation":
            return "INVALID_SCHEMA"
        if issue.keyword not in _VALUE_KEYWORDS:
            return "INVALID_SCHEMA"
    return "INVALID_PARAMETER"


def validate_command(command: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Validate an envelope + payload and return ``(normalized_command, warnings)``.

    The returned command is a deep copy with defaults filled in. Raises ``MBError``.
    """
    warnings: list[dict[str, Any]] = []
    if not isinstance(command, dict):
        raise MBError("INVALID_SCHEMA", "A command must be a JSON object.",
                      {"issues": [{"path": "$", "message": "expected object", "keyword": "type"}], "issue_count": 1})

    version = command.get("schema_version")
    if isinstance(version, str):
        match = _VERSION_RE.match(version)
        if match:
            major, minor = int(match.group(1)), int(match.group(2))
            if major != SCHEMA_MAJOR:
                raise MBError(
                    "UNSUPPORTED_VERSION",
                    f"schema_version {version} is not supported; this engine implements {SCHEMA_MAJOR}.{SCHEMA_MINOR}.",
                    {"received": version, "supported_major": SCHEMA_MAJOR, "supported": f"{SCHEMA_MAJOR}.{SCHEMA_MINOR}"},
                )
            if minor > SCHEMA_MINOR:
                warnings.append({
                    "code": "SCHEMA_MINOR_NEWER",
                    "message": f"Command uses schema {version}; engine implements {SCHEMA_MAJOR}.{SCHEMA_MINOR}. Newer fields are rejected.",
                })

    validator = _validator("command")
    issues = validator.errors(command)
    if issues:
        code = classify_issues(issues)
        first = issues[0]
        raise MBError(code, f"Command rejected: {first.path} {first.message}.", _issues_details(issues))

    normalized = copy.deepcopy(command)
    normalized.setdefault("dry_run", False)
    normalized.setdefault("character_id", None)
    normalized.setdefault("operation_id", None)
    payload_schema = validator.root["$defs"].get(f"payload_{normalized['operation']}")
    if payload_schema is not None:
        fill_defaults(validator, normalized["payload"], payload_schema)
    return normalized, warnings


def _deref(validator: Validator, schema: Any) -> Any:
    seen = 0
    while isinstance(schema, dict) and "$ref" in schema and "properties" not in schema and "items" not in schema:
        schema = validator.resolve(schema["$ref"])
        seen += 1
        if seen > 32:
            break
    return schema


def _default_of(validator: Validator, schema: Any) -> Any:
    seen = 0
    while isinstance(schema, dict):
        if "default" in schema:
            return copy.deepcopy(schema["default"])
        if "$ref" not in schema:
            return _MISSING
        schema = validator.resolve(schema["$ref"])
        seen += 1
        if seen > 32:
            return _MISSING
    return _MISSING


def fill_defaults(validator: Validator, instance: Any, schema: Any) -> None:
    """Fill ``default`` values for absent object properties, recursively, in place."""
    resolved = _deref(validator, schema)
    if not isinstance(resolved, dict):
        return
    if isinstance(instance, dict):
        for key, sub in resolved.get("properties", {}).items():
            if key not in instance:
                value = _default_of(validator, sub)
                if value is not _MISSING:
                    instance[key] = value
            else:
                fill_defaults(validator, instance[key], sub)
    elif isinstance(instance, list) and "items" in resolved and isinstance(resolved["items"], dict):
        for item in instance:
            fill_defaults(validator, item, resolved["items"])


def validate_document(name: str, document: Any) -> list[Issue]:
    """Validate any bundled document type (``response``, ``rig_profile``, ``viseme_cues``)."""
    return _validator(name).errors(document)
