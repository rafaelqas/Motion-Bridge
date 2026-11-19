"""Dependency-free validator for the JSON Schema (draft 2020-12) subset used by MotionBridge.

Blender's embedded Python does not ship ``jsonschema``, and the plan forbids installing
packages at runtime. This module implements exactly the keywords our schemas use, and
reports every problem with a JSON path (``$.payload.strength``) so agents can self-correct.

Supported keywords: ``$ref`` (local pointers), ``type``, ``enum``, ``const``,
``minimum``/``maximum``/``exclusiveMinimum``/``exclusiveMaximum``, ``minLength``/
``maxLength``/``pattern``, ``items``/``prefixItems``/``minItems``/``maxItems``/
``uniqueItems``, ``properties``/``patternProperties``/``additionalProperties``/
``propertyNames``/``required``/``minProperties``/``maxProperties``/``dependentRequired``,
``allOf``/``anyOf``/``oneOf``/``not``/``if``/``then``/``else``. Annotations such as
``description``, ``title`` and ``default`` are ignored during validation.
Non-finite numbers (NaN, Infinity) are always rejected.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from typing import Any, Iterator

_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

_KNOWN_KEYWORDS = frozenset(
    {
        "$schema", "$id", "$defs", "$ref", "$comment", "title", "description", "default",
        "examples", "type", "enum", "const", "minimum", "maximum", "exclusiveMinimum",
        "exclusiveMaximum", "minLength", "maxLength", "pattern", "items", "prefixItems",
        "minItems", "maxItems", "uniqueItems", "properties", "patternProperties",
        "additionalProperties", "propertyNames", "required", "minProperties",
        "maxProperties", "dependentRequired", "allOf", "anyOf", "oneOf", "not", "if",
        "then", "else",
    }
)


class SchemaDefinitionError(Exception):
    """The schema itself is malformed or uses an unsupported feature."""


@dataclass(frozen=True)
class Issue:
    path: str
    message: str
    keyword: str

    def to_dict(self) -> dict[str, str]:
        return {"path": self.path, "message": self.message, "keyword": self.keyword}


def child_path(path: str, key: str | int) -> str:
    if isinstance(key, int):
        return f"{path}[{key}]"
    if _IDENT.match(key):
        return f"{path}.{key}"
    return f"{path}[{json.dumps(key)}]"


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_type(value: Any, type_name: str) -> bool:
    if type_name == "null":
        return value is None
    if type_name == "boolean":
        return isinstance(value, bool)
    if type_name == "integer":
        if isinstance(value, bool):
            return False
        if isinstance(value, int):
            return True
        return isinstance(value, float) and math.isfinite(value) and value.is_integer()
    if type_name == "number":
        return _is_number(value)
    if type_name == "string":
        return isinstance(value, str)
    if type_name == "array":
        return isinstance(value, (list, tuple))
    if type_name == "object":
        return isinstance(value, dict)
    raise SchemaDefinitionError(f"Unknown type in schema: {type_name}")


def _type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, (list, tuple)):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def json_equal(a: Any, b: Any) -> bool:
    """Equality with JSON semantics: 1 == 1.0, but True != 1."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if _is_number(a) and _is_number(b):
        return a == b
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(json_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(json_equal(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def _short(value: Any, limit: int = 60) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        text = repr(value)
    return text if len(text) <= limit else text[: limit - 3] + "..."


class Validator:
    """Validates instances against one root schema (with local ``$ref`` support)."""

    def __init__(self, schema: dict[str, Any], *, strict_keywords: bool = True) -> None:
        if not isinstance(schema, dict):
            raise SchemaDefinitionError("Root schema must be an object")
        self.root = schema
        self._regex: dict[str, re.Pattern[str]] = {}
        if strict_keywords:
            self._check_keywords(schema, "#")

    # -- schema helpers -------------------------------------------------
    def _check_keywords(self, node: Any, where: str) -> None:
        if isinstance(node, bool):
            return
        if not isinstance(node, dict):
            raise SchemaDefinitionError(f"Schema at {where} must be an object or boolean")
        unknown = set(node) - _KNOWN_KEYWORDS
        if unknown:
            raise SchemaDefinitionError(f"Unsupported keyword(s) {sorted(unknown)} at {where}")
        for key in ("properties", "patternProperties", "$defs"):
            for name, sub in node.get(key, {}).items():
                self._check_keywords(sub, f"{where}/{key}/{name}")
        for key in ("items", "additionalProperties", "propertyNames", "not", "if", "then", "else"):
            if key in node and not isinstance(node[key], bool):
                self._check_keywords(node[key], f"{where}/{key}")
        for key in ("allOf", "anyOf", "oneOf", "prefixItems"):
            for i, sub in enumerate(node.get(key, [])):
                self._check_keywords(sub, f"{where}/{key}/{i}")

    def resolve(self, ref: str) -> Any:
        if not ref.startswith("#"):
            raise SchemaDefinitionError(f"Only local $ref is supported, got {ref!r}")
        node: Any = self.root
        pointer = ref[1:]
        if pointer in ("", "/"):
            return node
        for raw in pointer.lstrip("/").split("/"):
            part = raw.replace("~1", "/").replace("~0", "~")
            if isinstance(node, dict) and part in node:
                node = node[part]
            else:
                raise SchemaDefinitionError(f"Unresolvable $ref {ref!r}")
        return node

    def _pattern(self, pattern: str) -> re.Pattern[str]:
        compiled = self._regex.get(pattern)
        if compiled is None:
            compiled = re.compile(pattern)
            self._regex[pattern] = compiled
        return compiled

    # -- public API -----------------------------------------------------
    def errors(self, instance: Any, schema: Any = None, path: str = "$") -> list[Issue]:
        target = self.root if schema is None else schema
        return list(self._validate(instance, target, path))

    def is_valid(self, instance: Any, schema: Any = None) -> bool:
        target = self.root if schema is None else schema
        for _ in self._validate(instance, target, "$"):
            return False
        return True

    # -- core -----------------------------------------------------------
    def _validate(self, inst: Any, schema: Any, path: str) -> Iterator[Issue]:
        if schema is True:
            return
        if schema is False:
            yield Issue(path, "no value is allowed here", "false")
            return
        if not isinstance(schema, dict):
            raise SchemaDefinitionError(f"Invalid schema node at {path}")

        if "$ref" in schema:
            yield from self._validate(inst, self.resolve(schema["$ref"]), path)

        if "type" in schema:
            declared = schema["type"]
            types = [declared] if isinstance(declared, str) else list(declared)
            if not any(_is_type(inst, t) for t in types):
                yield Issue(path, f"expected {' or '.join(types)}, got {_type_name(inst)}", "type")
                return

        if _is_number(inst) and not math.isfinite(inst):
            yield Issue(path, "non-finite numbers (NaN/Infinity) are not allowed", "finite")
            return

        if "enum" in schema and not any(json_equal(inst, e) for e in schema["enum"]):
            allowed = ", ".join(_short(e, 30) for e in schema["enum"])
            yield Issue(path, f"must be one of: {allowed}", "enum")
        if "const" in schema and not json_equal(inst, schema["const"]):
            yield Issue(path, f"must be {_short(schema['const'])}", "const")

        if _is_number(inst):
            yield from self._numeric(inst, schema, path)
        elif isinstance(inst, str):
            yield from self._string(inst, schema, path)
        elif isinstance(inst, (list, tuple)):
            yield from self._array(inst, schema, path)
        elif isinstance(inst, dict):
            yield from self._object(inst, schema, path)

        for sub in schema.get("allOf", ()):
            yield from self._validate(inst, sub, path)

        if "anyOf" in schema:
            branches = [list(self._validate(inst, sub, path)) for sub in schema["anyOf"]]
            if not any(not b for b in branches):
                best = min(branches, key=len)
                yield Issue(path, "does not match any of the allowed alternatives", "anyOf")
                yield from best

        if "oneOf" in schema:
            branches = [list(self._validate(inst, sub, path)) for sub in schema["oneOf"]]
            matched = sum(1 for b in branches if not b)
            if matched == 0:
                best = min(branches, key=len)
                yield Issue(path, "does not match any of the allowed alternatives", "oneOf")
                yield from best
            elif matched > 1:
                yield Issue(path, f"matches {matched} alternatives, expected exactly one", "oneOf")

        if "not" in schema and self.is_valid(inst, schema["not"]):
            yield Issue(path, "matches a forbidden combination", "not")

        if "if" in schema:
            if self.is_valid(inst, schema["if"]):
                if "then" in schema:
                    yield from self._validate(inst, schema["then"], path)
            elif "else" in schema:
                yield from self._validate(inst, schema["else"], path)

    def _numeric(self, inst: float, schema: dict[str, Any], path: str) -> Iterator[Issue]:
        if "minimum" in schema and inst < schema["minimum"]:
            yield Issue(path, f"must be >= {schema['minimum']}", "minimum")
        if "maximum" in schema and inst > schema["maximum"]:
            yield Issue(path, f"must be <= {schema['maximum']}", "maximum")
        if "exclusiveMinimum" in schema and inst <= schema["exclusiveMinimum"]:
            yield Issue(path, f"must be > {schema['exclusiveMinimum']}", "exclusiveMinimum")
        if "exclusiveMaximum" in schema and inst >= schema["exclusiveMaximum"]:
            yield Issue(path, f"must be < {schema['exclusiveMaximum']}", "exclusiveMaximum")

    def _string(self, inst: str, schema: dict[str, Any], path: str) -> Iterator[Issue]:
        if "minLength" in schema and len(inst) < schema["minLength"]:
            yield Issue(path, f"must have at least {schema['minLength']} characters", "minLength")
        if "maxLength" in schema and len(inst) > schema["maxLength"]:
            yield Issue(path, f"must have at most {schema['maxLength']} characters", "maxLength")
        if "pattern" in schema and not self._pattern(schema["pattern"]).search(inst):
            yield Issue(path, f"does not match pattern {schema['pattern']}", "pattern")

    def _array(self, inst: list[Any] | tuple[Any, ...], schema: dict[str, Any], path: str) -> Iterator[Issue]:
        if "minItems" in schema and len(inst) < schema["minItems"]:
            yield Issue(path, f"must have at least {schema['minItems']} items", "minItems")
        if "maxItems" in schema and len(inst) > schema["maxItems"]:
            yield Issue(path, f"must have at most {schema['maxItems']} items", "maxItems")
        prefix = schema.get("prefixItems", [])
        for i, sub in enumerate(prefix):
            if i < len(inst):
                yield from self._validate(inst[i], sub, child_path(path, i))
        if "items" in schema:
            for i in range(len(prefix), len(inst)):
                yield from self._validate(inst[i], schema["items"], child_path(path, i))
        if schema.get("uniqueItems"):
            seen: list[Any] = []
            for i, item in enumerate(inst):
                if any(json_equal(item, prev) for prev in seen):
                    yield Issue(child_path(path, i), "duplicate item", "uniqueItems")
                seen.append(item)

    def _object(self, inst: dict[str, Any], schema: dict[str, Any], path: str) -> Iterator[Issue]:
        for name in schema.get("required", ()):
            if name not in inst:
                yield Issue(child_path(path, name), "is required", "required")
        if "minProperties" in schema and len(inst) < schema["minProperties"]:
            yield Issue(path, f"must have at least {schema['minProperties']} properties", "minProperties")
        if "maxProperties" in schema and len(inst) > schema["maxProperties"]:
            yield Issue(path, f"must have at most {schema['maxProperties']} properties", "maxProperties")
        for name, deps in schema.get("dependentRequired", {}).items():
            if name in inst:
                for dep in deps:
                    if dep not in inst:
                        yield Issue(child_path(path, dep), f"is required when '{name}' is present", "dependentRequired")
        props = schema.get("properties", {})
        patterns = schema.get("patternProperties", {})
        for key, value in inst.items():
            if not isinstance(key, str):
                yield Issue(path, "object keys must be strings", "type")
                continue
            sub_path = child_path(path, key)
            matched = False
            if key in props:
                matched = True
                yield from self._validate(value, props[key], sub_path)
            for pattern, sub in patterns.items():
                if self._pattern(pattern).search(key):
                    matched = True
                    yield from self._validate(value, sub, sub_path)
            if not matched and "additionalProperties" in schema:
                extra = schema["additionalProperties"]
                if extra is False:
                    yield Issue(sub_path, "unknown field (not allowed by the schema)", "additionalProperties")
                else:
                    yield from self._validate(value, extra, sub_path)
            if "propertyNames" in schema:
                for issue in self._validate(key, schema["propertyNames"], sub_path):
                    yield Issue(issue.path, f"invalid key: {issue.message}", "propertyNames")
