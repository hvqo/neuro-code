#!/usr/bin/env python3
"""Export deterministic JSON Schema contracts for the Neuro Code desktop server.

Usage::

    uv run python scripts/export_server_contracts.py           # write contracts/server-schemas.json
    uv run python scripts/export_server_contracts.py --check   # fail if the committed file is stale
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from pydantic.json_schema import models_json_schema

_REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
_SRC_ROOT = _REPOSITORY_ROOT / "src"
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))

from neuro_code.interfaces.server.schemas import (  # noqa: E402
    API_VERSION,
    export_contract_models,
    export_contract_unions,
)

DEFAULT_OUTPUT_PATH = _REPOSITORY_ROOT / "contracts" / "server-schemas.json"


def build_server_contract_document() -> dict[str, Any]:
    """Build a deterministic, json-schema-to-typescript friendly JSON Schema bundle."""

    models = export_contract_models()
    unions = export_contract_unions()

    ordered_model_names = sorted(models)
    ordered_union_names = sorted(unions)

    _, combined = models_json_schema(
        [(models[name], "validation") for name in ordered_model_names],
        title="NeuroCodeDesktopServerContracts",
    )
    defs: dict[str, Any] = dict(combined.get("$defs", {}))
    for name in ordered_model_names:
        if name not in defs:
            defs[name] = models[name].model_json_schema()

    for union_name in ordered_union_names:
        union_schema = unions[union_name].json_schema()
        nested_defs = union_schema.pop("$defs", None)
        if isinstance(nested_defs, dict):
            for def_name, def_schema in nested_defs.items():
                defs.setdefault(def_name, def_schema)
        defs[union_name] = union_schema

    sorted_defs = {key: defs[key] for key in sorted(defs)}
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "NeuroCodeDesktopServerContracts",
        "api_version": API_VERSION,
        "exported_models": ordered_model_names,
        "exported_unions": ordered_union_names,
        "type": "object",
        "additionalProperties": False,
        "properties": {
            name: {"$ref": f"#/$defs/{name}"}
            for name in sorted([*ordered_model_names, *ordered_union_names])
        },
        "$defs": sorted_defs,
    }


def render_server_contract_json() -> str:
    """Render the contract document as canonical sorted JSON text."""

    document = build_server_contract_document()
    return json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    check_mode = "--check" in arguments
    unknown = [arg for arg in arguments if arg != "--check"]
    if unknown:
        print(f"unknown option(s): {' '.join(unknown)}", file=sys.stderr)
        return 2

    rendered = render_server_contract_json()
    if check_mode:
        if not DEFAULT_OUTPUT_PATH.is_file():
            print(
                f"server contracts missing: {DEFAULT_OUTPUT_PATH}; "
                "run 'uv run python scripts/export_server_contracts.py'",
                file=sys.stderr,
            )
            return 1
        existing = DEFAULT_OUTPUT_PATH.read_text(encoding="utf-8")
        if existing != rendered:
            print(
                f"server contracts out of date: {DEFAULT_OUTPUT_PATH}; "
                "run 'uv run python scripts/export_server_contracts.py'",
                file=sys.stderr,
            )
            return 1
        models_count = len(export_contract_models())
        unions_count = len(export_contract_unions())
        print(
            f"server contracts ok: api {API_VERSION}, "
            f"{models_count} models and {unions_count} unions synchronized"
        )
        return 0

    DEFAULT_OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    DEFAULT_OUTPUT_PATH.write_text(rendered, encoding="utf-8", newline="\n")
    print(
        f"wrote {DEFAULT_OUTPUT_PATH} "
        f"({len(export_contract_models())} models, {len(export_contract_unions())} unions)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
