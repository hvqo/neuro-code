"""Normalize JSON Schema 2020-12 tool definitions to Gemini's Schema subset.

将 JSON Schema 2020-12 工具定义归一化为 Gemini Schema 子集.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

_ALLOWED_GEMINI_SCHEMA_KEYS = frozenset(
    {
        "type",
        "format",
        "title",
        "description",
        "nullable",
        "enum",
        "maxItems",
        "minItems",
        "properties",
        "required",
        "minProperties",
        "maxProperties",
        "minLength",
        "maxLength",
        "pattern",
        "items",
        "minimum",
        "maximum",
        "anyOf",
        "propertyOrdering",
    }
)
_SUPPORTED_TYPES = frozenset({"string", "number", "integer", "boolean", "array", "object"})


def _resolve_ref(
    ref: str,
    root: Mapping[str, Any],
) -> Mapping[str, Any] | None:
    if not ref.startswith("#/"):
        return None
    target: object = root
    for segment in ref[2:].split("/"):
        decoded = segment.replace("~1", "/").replace("~0", "~")
        if not isinstance(target, Mapping) or decoded not in target:
            return None
        target = target[decoded]
    return target if isinstance(target, Mapping) else None


def _is_null_branch(schema: object) -> bool:
    if not isinstance(schema, Mapping):
        return False
    raw_type = schema.get("type")
    return raw_type == "null" or (isinstance(raw_type, list) and raw_type == ["null"])


def _infer_const_type(value: object) -> str | None:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, Mapping):
        return "object"
    return None


def _normalize_node(
    node: Mapping[str, Any],
    root: Mapping[str, Any],
    seen_refs: frozenset[str],
) -> dict[str, Any]:
    working = dict(node)

    # Resolve local $ref before processing keywords.
    ref = working.pop("$ref", None)
    if isinstance(ref, str) and ref not in seen_refs:
        resolved = _resolve_ref(ref, root)
        if resolved is not None:
            merged = dict(resolved)
            for key, value in working.items():
                if key not in merged or key in {"description", "title"}:
                    merged[key] = value
            return _normalize_node(merged, root, seen_refs | {ref})

    # Flatten allOf branches when present.
    raw_all_of = working.pop("allOf", None)
    if isinstance(raw_all_of, list) and raw_all_of:
        merged_props: dict[str, Any] = {}
        merged_required: list[str] = []
        base: dict[str, Any] = {}
        for branch in raw_all_of:
            if not isinstance(branch, Mapping):
                continue
            normalized_branch = _normalize_node(branch, root, seen_refs)
            if isinstance(normalized_branch.get("properties"), Mapping):
                merged_props.update(normalized_branch["properties"])
            if isinstance(normalized_branch.get("required"), list):
                for req in normalized_branch["required"]:
                    if isinstance(req, str) and req not in merged_required:
                        merged_required.append(req)
            for key, value in normalized_branch.items():
                if key not in {"properties", "required"} and key not in base:
                    base[key] = value
        if merged_props:
            existing_props = working.get("properties")
            if isinstance(existing_props, Mapping):
                merged_props.update(existing_props)
            working["properties"] = merged_props
            base.setdefault("type", "object")
        if merged_required:
            existing_req = working.get("required")
            if isinstance(existing_req, list):
                for req in existing_req:
                    if isinstance(req, str) and req not in merged_required:
                        merged_required.append(req)
            working["required"] = merged_required
        for key, value in base.items():
            working.setdefault(key, value)

    # Handle nullable anyOf / oneOf unions (e.g. [{"type": "string"}, {"type": "null"}]).
    for union_key in ("anyOf", "oneOf"):
        raw_union = working.get(union_key)
        if not isinstance(raw_union, list):
            continue
        has_null = any(_is_null_branch(branch) for branch in raw_union)
        non_null = [
            branch
            for branch in raw_union
            if isinstance(branch, Mapping) and not _is_null_branch(branch)
        ]
        working.pop(union_key, None)
        if len(non_null) == 1:
            inner = _normalize_node(non_null[0], root, seen_refs)
            if has_null:
                inner["nullable"] = True
            for meta in ("description", "title"):
                if meta in working and meta not in inner and isinstance(working[meta], str):
                    inner[meta] = working[meta]
            for key, value in inner.items():
                working.setdefault(key, value)
            if has_null:
                working["nullable"] = True
        elif non_null:
            working["anyOf"] = [_normalize_node(branch, root, seen_refs) for branch in non_null]
            if has_null:
                working["nullable"] = True
        elif has_null:
            working.setdefault("type", "string")
            working["nullable"] = True

    # Convert const to single-value enum.
    if "const" in working:
        const_value = working.pop("const")
        if const_value is None:
            working.setdefault("type", "string")
            working["nullable"] = True
        else:
            inferred = _infer_const_type(const_value)
            if inferred is not None:
                working.setdefault("type", inferred)
            if isinstance(const_value, str):
                working["enum"] = [const_value]

    # Normalize type unions (e.g. ["string", "null"]).
    raw_type = working.get("type")
    if isinstance(raw_type, list):
        has_null = "null" in raw_type
        non_null_types = [
            item
            for item in raw_type
            if isinstance(item, str) and item != "null" and item in _SUPPORTED_TYPES
        ]
        if non_null_types:
            working["type"] = non_null_types[0]
        else:
            working["type"] = "string"
        if has_null:
            working["nullable"] = True
    elif isinstance(raw_type, str):
        if raw_type == "null":
            working["type"] = "string"
            working["nullable"] = True
        elif raw_type not in _SUPPORTED_TYPES:
            working.pop("type", None)

    result: dict[str, Any] = {}
    for key, value in working.items():
        if key not in _ALLOWED_GEMINI_SCHEMA_KEYS:
            continue
        if key == "properties":
            if isinstance(value, Mapping):
                result["properties"] = {
                    prop_name: _normalize_node(prop_schema, root, seen_refs)
                    for prop_name, prop_schema in value.items()
                    if isinstance(prop_name, str) and isinstance(prop_schema, Mapping)
                }
            continue
        if key == "items":
            if isinstance(value, Mapping):
                result["items"] = _normalize_node(value, root, seen_refs)
            elif isinstance(value, list) and value and isinstance(value[0], Mapping):
                result["items"] = _normalize_node(value[0], root, seen_refs)
            continue
        if key == "anyOf":
            if isinstance(value, list):
                normalized_branches = [
                    _normalize_node(branch, root, seen_refs)
                    if not isinstance(branch, dict) or set(branch) - _ALLOWED_GEMINI_SCHEMA_KEYS
                    else branch
                    for branch in value
                    if isinstance(branch, Mapping)
                ]
                if normalized_branches:
                    result["anyOf"] = normalized_branches
            continue
        if key == "enum":
            if isinstance(value, list) and value:
                if all(isinstance(item, str) for item in value):
                    result["enum"] = list(value)
                elif result.get("type") == "string" or working.get("type") == "string":
                    result["enum"] = [str(item) for item in value if item is not None]
            continue
        if key == "required":
            if isinstance(value, list):
                req_items = [item for item in value if isinstance(item, str)]
                if req_items:
                    result["required"] = req_items
            continue
        result[key] = value

    if "required" in result and "properties" in result:
        valid_props = set(result["properties"])
        filtered = [name for name in result["required"] if name in valid_props]
        if filtered:
            result["required"] = filtered
        else:
            result.pop("required", None)

    if "enum" in result and "type" not in result and "anyOf" not in result:
        result["type"] = "string"

    if "properties" in result and "type" not in result and "anyOf" not in result:
        result["type"] = "object"

    if "items" in result and "type" not in result and "anyOf" not in result:
        result["type"] = "array"

    return result


def normalize_gemini_schema(schema: Mapping[str, Any]) -> dict[str, Any]:
    """Convert a JSON Schema 2020-12 mapping into Gemini's supported Schema subset.

    将 JSON Schema 2020-12 映射转换为 Gemini 支持的 Schema 子集.
    """

    normalized = _normalize_node(schema, schema, frozenset())
    if not normalized:
        return {"type": "object"}
    return normalized


__all__ = ["normalize_gemini_schema"]
