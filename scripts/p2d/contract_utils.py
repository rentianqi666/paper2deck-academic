"""Contract parsing and strict JSON-Schema/path validation helpers."""

from __future__ import annotations

import re
from typing import Any, Optional


PLACEHOLDER_VALUES = {
    "",
    "tbd",
    "todo",
    "not available",
    "not_available",
    "n/a",
    "na",
    "null",
    "none",
    "placeholder",
}


def is_empty_value(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return value.strip().lower() in PLACEHOLDER_VALUES
    if isinstance(value, (list, dict, tuple, set)):
        return len(value) == 0
    return False


def get_path(data: Any, path: str) -> tuple[bool, Any]:
    """Resolve a dotted path exactly (no recursive search)."""
    if not path:
        return True, data
    current = data
    for part in str(path).replace("/", ".").split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        elif isinstance(current, list) and part.isdigit() and int(part) < len(current):
            current = current[int(part)]
        else:
            return False, None
    return True, current


def _looks_like_schema(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    if any(key in value for key in ("properties", "required", "allOf", "anyOf", "oneOf", "$ref")):
        return True
    if str(value.get("type", "")).lower() in {"object", "array", "string", "number", "integer", "boolean"}:
        return "$schema" in value or "additionalProperties" in value
    return False


def _extract_files(contract: dict[str, Any]) -> list[str]:
    files: list[str] = []
    for key in ("files", "required_files", "artifacts", "deliverables", "outputs", "required_outputs"):
        value = contract.get(key)
        if isinstance(value, list):
            for item in value:
                if isinstance(item, str):
                    files.append(item)
                elif isinstance(item, dict):
                    for k in ("path", "name", "file", "filename"):
                        if isinstance(item.get(k), str):
                            files.append(item[k])
                            break
        elif isinstance(value, dict):
            for item in value.values():
                if isinstance(item, str):
                    files.append(item)
                elif isinstance(item, dict):
                    for k in ("path", "name", "file", "filename"):
                        if isinstance(item.get(k), str):
                            files.append(item[k])
                            break
    return _unique(files)


def _unique(items: list[str]) -> list[str]:
    seen = set()
    out = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _extract_flat_fields(contract: dict[str, Any]) -> list[str]:
    fields: list[str] = []
    for key in ("fields", "required_fields", "result_fields", "schema_fields"):
        value = contract.get(key)
        if isinstance(value, list):
            fields.extend(str(item) for item in value)
        elif isinstance(value, dict):
            fields.extend(str(item) for item in value.keys())
    return _unique(fields)


def _resolve_ref(ref: str, root: Any) -> Any:
    if not isinstance(ref, str) or not ref.startswith("#/"):
        return None
    node = root
    for part in ref[2:].split("/"):
        part = part.replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict):
            node = node.get(part)
        else:
            return None
    return node


def schema_required_paths(schema: Any, root: Optional[Any] = None, prefix: str = "") -> list[str]:
    """Collect dotted required paths from an object-oriented JSON Schema."""
    root = schema if root is None else root
    if not isinstance(schema, dict):
        return []
    if "$ref" in schema:
        ref_schema = _resolve_ref(schema["$ref"], root)
        return schema_required_paths(ref_schema, root, prefix) if ref_schema is not None else []
    paths: list[str] = []
    for key in schema.get("required", []) or []:
        paths.append(_join_path(prefix, str(key)))
    properties = schema.get("properties") or {}
    if isinstance(properties, dict):
        for key, child in properties.items():
            child_path = _join_path(prefix, str(key))
            if isinstance(child, dict):
                required = child.get("required") or []
                if required:
                    paths.extend(schema_required_paths(child, root, child_path))
                else:
                    # Non-required properties still need a top-level field when
                    # they are part of the root schema; value may be null.
                    pass
    return _unique(paths)


def _join_path(prefix: str, key: str) -> str:
    return f"{prefix}.{key}" if prefix else key


def _type_ok(value: Any, expected: str) -> bool:
    expected = expected.lower()
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    if expected == "string":
        return isinstance(value, str)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "null":
        return value is None
    return True


def validate_json_schema(data: Any, schema: Any, path: str = "$", root: Optional[Any] = None) -> list[str]:
    """A small, bounded JSON-Schema validator for contract-critical assertions.

    It intentionally does not implement the full specification; it covers the
    constructs that appear in task contracts: type, required, properties,
    items, enum, const, allOf/anyOf/oneOf, and local $ref.
    """
    root = schema if root is None else root
    if schema is True:
        return []
    if schema is False:
        return [f"{path}: schema forbids any value"]
    if not isinstance(schema, dict):
        return []
    if schema == {}:
        return []
    if "$ref" in schema:
        resolved = _resolve_ref(schema["$ref"], root)
        if resolved is None:
            return [f"{path}: unresolved $ref {schema['$ref']}"]
        return validate_json_schema(data, resolved, path, root)

    errors: list[str] = []
    for key in ("allOf",):
        for child in schema.get(key, []) or []:
            errors.extend(validate_json_schema(data, child, path, root))
    if "anyOf" in schema:
        if not any(not validate_json_schema(data, child, path, root) for child in schema["anyOf"]):
            errors.append(f"{path}: does not satisfy anyOf")
    if "oneOf" in schema:
        matches = sum(1 for child in schema["oneOf"] if not validate_json_schema(data, child, path, root))
        if matches != 1:
            errors.append(f"{path}: expected exactly one oneOf branch, got {matches}")
    if "not" in schema and not validate_json_schema(data, schema["not"], path, root):
        errors.append(f"{path}: matches a forbidden schema")
    if "const" in schema and data != schema["const"]:
        errors.append(f"{path}: expected const {schema['const']!r}")
    if "enum" in schema and data not in schema["enum"]:
        errors.append(f"{path}: value not in enum")
    expected = schema.get("type")
    if expected:
        types = expected if isinstance(expected, list) else [expected]
        if not any(_type_ok(data, str(item)) for item in types):
            errors.append(f"{path}: expected type {types}, got {type(data).__name__}")
            return errors
    if isinstance(data, str):
        if "minLength" in schema and len(data) < int(schema["minLength"]):
            errors.append(f"{path}: shorter than minLength {schema['minLength']}")
        if "pattern" in schema:
            try:
                if not re.search(str(schema["pattern"]), data):
                    errors.append(f"{path}: does not match pattern")
            except re.error:
                pass
    if isinstance(data, (int, float)) and not isinstance(data, bool):
        if "minimum" in schema and data < schema["minimum"]:
            errors.append(f"{path}: below minimum {schema['minimum']}")
        if "maximum" in schema and data > schema["maximum"]:
            errors.append(f"{path}: above maximum {schema['maximum']}")
    if isinstance(data, dict):
        for key in schema.get("required", []) or []:
            if key not in data or is_empty_value(data[key]):
                errors.append(f"{path}.{key}: required but missing/empty")
        properties = schema.get("properties") or {}
        if isinstance(properties, dict):
            for key, child in properties.items():
                if key in data:
                    errors.extend(validate_json_schema(data[key], child, f"{path}.{key}", root))
        additional = schema.get("additionalProperties")
        if additional is False and isinstance(properties, dict):
            for key in data:
                if key not in properties:
                    errors.append(f"{path}.{key}: additional property not allowed")
        elif isinstance(additional, dict):
            for key, value in data.items():
                if key not in properties:
                    errors.extend(validate_json_schema(value, additional, f"{path}.{key}", root))
    if isinstance(data, list):
        if "minItems" in schema and len(data) < int(schema["minItems"]):
            errors.append(f"{path}: fewer than minItems {schema['minItems']}")
        if isinstance(schema.get("items"), dict):
            for idx, value in enumerate(data):
                errors.extend(validate_json_schema(value, schema["items"], f"{path}[{idx}]", root))
    return errors


def collect_contract_specs(output_contract: Any) -> dict[str, Any]:
    """Return files, top-level fields, required paths, and optional schema."""
    files: list[str] = []
    fields: list[str] = []
    schema: Any = None
    required_paths: list[str] = []
    if output_contract is None:
        return {"files": [], "fields": [], "required_paths": [], "schema": None}
    if isinstance(output_contract, list):
        for item in output_contract:
            if isinstance(item, str):
                if re.search(r"\.(pptx|pdf|json|md|png|csv)$", item, re.I):
                    files.append(item)
                else:
                    fields.append(str(item))
        fields = _unique(fields)
        required_paths = list(fields)
        return {"files": _unique(files), "fields": fields, "required_paths": required_paths, "schema": None}
    if not isinstance(output_contract, dict):
        return {"files": [], "fields": [], "required_paths": [], "schema": None}

    files = _extract_files(output_contract)
    flat_fields = _extract_flat_fields(output_contract)
    for key in ("schema", "result_schema", "json_schema", "output_schema"):
        value = output_contract.get(key)
        if isinstance(value, dict):
            schema = value
            break
    if schema is None and _looks_like_schema(output_contract):
        schema = output_contract
    if schema is not None:
        properties = schema.get("properties") or {}
        if isinstance(properties, dict):
            fields = _unique(list(properties.keys()) + flat_fields)
        else:
            fields = flat_fields
        required_paths = schema_required_paths(schema)
        if not required_paths:
            required_paths = fields
    else:
        fields = flat_fields
        if not fields:
            for key, value in output_contract.items():
                if isinstance(value, (str, dict, list)):
                    fields.append(str(key))
        fields = _unique(fields)
        required_paths = list(fields)
    return {
        "files": _unique(files),
        "fields": fields,
        "required_paths": _unique(required_paths),
        "schema": schema,
    }
