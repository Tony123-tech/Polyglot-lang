"""SARIF 2.1.0 output for Polyglot diagnostics (item 9)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

SARIF_VERSION = "2.1.0"
SARIF_SCHEMA = "https://json.schemastore.org/sarif-2.1.0.json"


def _rule(code: str | None) -> dict[str, Any]:
    if not code:
        return {
            "id": "polyglot",
            "name": "Polyglot diagnostic",
            "shortDescription": {"text": "Polyglot diagnostic"},
        }
    return {
        "id": code,
        "name": code,
        "shortDescription": {"text": f"Polyglot error {code}"},
        "helpUri": f"https://polyglot-lang.dev/docs/errors/{code}.md",
    }


def diagnostic_to_result(
    payload: dict[str, Any], *, source_path: str | None = None
) -> dict[str, Any]:
    """Convert one `_error_payload` mapping into a SARIF result."""
    code = payload.get("code")
    message = str(payload.get("message") or "diagnostic")
    line = payload.get("line")
    col = payload.get("col")
    result: dict[str, Any] = {
        "ruleId": code or "polyglot",
        "level": "error",
        "message": {"text": message},
        "properties": {
            "polyglot/autofixable": bool(payload.get("autofixable")),
        },
    }
    path = payload.get("file") or payload.get("source") or source_path
    if path:
        region: dict[str, int] = {}
        if isinstance(line, int) and line > 0:
            region["startLine"] = line
        if isinstance(col, int) and col > 0:
            region["startColumn"] = col
        location: dict[str, Any] = {
            "physicalLocation": {
                "artifactLocation": {"uri": str(path).replace("\\", "/")},
            }
        }
        if region:
            location["physicalLocation"]["region"] = region
        result["locations"] = [location]
    fix = payload.get("fix")
    if isinstance(fix, dict) and fix.get("edits"):
        result["fixes"] = [
            {
                "description": {"text": str(fix.get("message") or "apply fix")},
            }
        ]
    return result


def build_sarif(
    diagnostics: list[dict[str, Any]],
    *,
    source_path: str | None = None,
    tool_version: str = "0.5.0",
) -> dict[str, Any]:
    """Build one SARIF log carrying a list of diagnostic payloads."""
    rules: dict[str, dict[str, Any]] = {}
    results: list[dict[str, Any]] = []
    for payload in diagnostics:
        result = diagnostic_to_result(payload, source_path=source_path)
        results.append(result)
        rules[result["ruleId"]] = _rule(payload.get("code"))
    return {
        "version": SARIF_VERSION,
        "$schema": SARIF_SCHEMA,
        "runs": [
            {
                "tool": {
                    "driver": {
                        "name": "polyglot",
                        "version": tool_version,
                        "rules": list(rules.values()),
                    }
                },
                "results": results,
            }
        ],
    }


def for_error(
    payload: dict[str, Any], *, source_path: str | None = None
) -> dict[str, Any]:
    """Build a SARIF log for a single error payload."""
    return build_sarif([payload], source_path=source_path)


def file_stem(path: str | None) -> str | None:
    if not path:
        return None
    return Path(path).name
