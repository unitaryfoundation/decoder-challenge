# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: verify/envelope_schema.py
#   commit: 07896f457333dfe81903334aed01090c5ecc182a
#   adapted: header only
"""Validate submission.json against the vendored common envelope schema.

The schema lives in schemas/submission.schema.json, and schemas/PINS.json
records its SHA-256. A vendored schema that no longer matches its pin is
refused outright, so a schema can never change without that pin changing in
the same reviewed diff.

The validator implements exactly the JSON Schema keywords the envelope schema
uses: type, required, properties, additionalProperties, items, minItems,
pattern, enum, const, allOf, if/then, and the boolean schemas true and false.
Any other keyword is refused, so a schema update that needs more cannot be
silently half-checked.
"""

import hashlib
import json
import pathlib
import re

SCHEMAS = pathlib.Path(__file__).resolve().parent.parent / "schemas"
KNOWN = {"$schema", "$id", "title", "description", "type", "required", "properties", "additionalProperties",
         "items", "minItems", "pattern", "enum", "const", "allOf", "if", "then"}
TYPES = {"object": dict, "array": list, "string": str, "number": (int, float), "integer": int, "boolean": bool}


class SchemaError(Exception):
    """The vendored schema itself is unusable: drifted from its pin, or uses an unsupported keyword."""


def load(name="submission.schema.json"):
    pins = json.loads((SCHEMAS / "PINS.json").read_text())
    raw = (SCHEMAS / name).read_bytes()
    if pins.get(name) != hashlib.sha256(raw).hexdigest():
        raise SchemaError(f"schemas/{name} does not match its pin in schemas/PINS.json")
    schema = json.loads(raw)
    _check_keywords(schema)
    return schema


def _check_keywords(s):
    if isinstance(s, bool):
        return
    unknown = set(s) - KNOWN
    if unknown:
        raise SchemaError(f"unsupported schema keywords: {sorted(unknown)}")
    for sub in (s.get("properties") or {}).values():
        _check_keywords(sub)
    for key in ("items", "if", "then"):
        if key in s:
            _check_keywords(s[key])
    if isinstance(s.get("additionalProperties"), dict):
        _check_keywords(s["additionalProperties"])
    for sub in s.get("allOf", []):
        _check_keywords(sub)


def _type_ok(value, t):
    if t in ("number", "integer") and isinstance(value, bool):
        return False
    return isinstance(value, TYPES[t])


def errors(value, schema, path="$"):
    """Every way `value` fails `schema`, as readable messages; empty if it passes."""
    if schema is True:
        return []
    if schema is False:
        return [f"{path} is not allowed"]
    out = []
    if "type" in schema and not _type_ok(value, schema["type"]):
        return [f"{path} must be of type {schema['type']}"]
    if "const" in schema and value != schema["const"]:
        out.append(f"{path} must be {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        out.append(f"{path} must be one of {schema['enum']}")
    if "pattern" in schema and isinstance(value, str) and not re.search(schema["pattern"], value):
        out.append(f"{path} does not match {schema['pattern']!r}")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0):
            out.append(f"{path} needs at least {schema['minItems']} item(s)")
        if "items" in schema:
            for i, item in enumerate(value):
                out += errors(item, schema["items"], f"{path}[{i}]")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                out.append(f"{path}.{key} is required")
        props = schema.get("properties", {})
        for key, item in value.items():
            if key in props:
                out += errors(item, props[key], f"{path}.{key}")
            elif schema.get("additionalProperties", True) is False:
                out.append(f"{path}.{key} is not allowed")
            elif isinstance(schema.get("additionalProperties"), dict):
                out += errors(item, schema["additionalProperties"], f"{path}.{key}")
    for sub in schema.get("allOf", []):
        if "if" in sub:
            if not errors(value, sub["if"], path):
                out += errors(value, sub.get("then", True), path)
        else:
            out += errors(value, sub, path)
    return out
