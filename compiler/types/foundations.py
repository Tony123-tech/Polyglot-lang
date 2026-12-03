"""Higher-ranked bounds, GATs, and field-level borrow splitting.

This module is the type-foundations layer that the parser now preserves:

* a ``for<'a>`` binder is represented by :class:`ast.TypeHigherRanked` and a
  call-trait bound by :class:`ast.TypeBoundFn`;
* a GAT keeps its generic parameters on :class:`ast.TraitItem`;
* a borrow target is a dotted field path, so ``s.a`` and ``s.b`` are distinct
  regions while a borrow of ``s`` still conflicts with both.

The helpers are deterministic and pure Python.  They validate syntax and
lifetimes, substitute generic arguments, and decide field disjointness; they do
not lower these nodes to a backend or claim that rustc accepted a plan.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from typing import Any, NoReturn

import compiler.core.ast_nodes as ast
from compiler.frontend.errors import PolyglotError

__all__ = [
    "found_borrow_plan",
    "found_borrow_regions",
    "found_borrow_split",
    "found_field_path",
    "found_gat_fingerprint",
    "found_gat_impl_check",
    "found_gat_resolve",
    "found_gat_signature",
    "found_gat_substitute",
    "found_hrtb_alpha_match",
    "found_hrtb_check",
    "found_hrtb_fingerprint",
    "found_hrtb_substitute",
    "found_hrtb_validate",
]

_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_LIFETIME_RE = re.compile(r"'[A-Za-z_][A-Za-z0-9_]*\Z")
_PATH_RE = re.compile(
    r"[A-Za-z_][A-Za-z0-9_]*(?:\.(?:[A-Za-z_][A-Za-z0-9_]*|[0-9]+))*\Z"
)
_CALL_TRAITS = frozenset({"Fn", "FnMut", "FnOnce"})


def _fail(code: str, message: str) -> NoReturn:
    """Raise a structured foundations diagnostic."""
    raise PolyglotError(code, message, line=1, col=1, phase="types-foundations")


def _text(value: object, what: str) -> str:
    """Validate a non-empty string without a semicolon or newline."""
    if not isinstance(value, str):
        _fail("E003", f"{what} must be a str, got {type(value).__name__}")
    text = " ".join(value.split())
    if not text or ";" in text or "\n" in text:
        _fail("E003", f"{what} must be a non-empty type expression")
    if text.count("<") != text.count(">"):
        _fail("E001", f"{what} has unbalanced generics: {text!r}")
    return text


def _identifier(value: object, what: str) -> str:
    """Validate a Rust identifier."""
    text = _text(value, what)
    if _IDENT_RE.fullmatch(text) is None:
        _fail("E003", f"{what} must be a valid identifier, got {text!r}")
    return text


def _lifetime(value: object, what: str) -> str:
    """Validate a lifetime token including its leading quote."""
    text = _text(value, what)
    if _LIFETIME_RE.fullmatch(text) is None:
        _fail("E003", f"{what} must be a lifetime, got {text!r}")
    return text


def _type_text(value: object, what: str) -> str:
    """Return canonical text for an AST type or a simple type string."""
    if isinstance(value, ast.Type):
        return ast.type_display_name(value)
    return _text(value, what)


def _sequence(value: object, what: str) -> list[Any]:
    """Validate a non-string sequence."""
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        _fail("E003", f"{what} must be a sequence")
    return list(value)


def _mapping(value: object, what: str) -> Mapping[Any, Any]:
    """Validate a mapping."""
    if not isinstance(value, Mapping):
        _fail("E003", f"{what} must be a mapping")
    return value


# ---------------------------------------------------------------------------
# Higher-ranked trait bounds
# ---------------------------------------------------------------------------


def found_hrtb_validate(node: object) -> dict[str, Any]:
    """Validate ``for<'a> Fn(...)`` shape and report which binders are used."""
    if not isinstance(node, ast.TypeHigherRanked):
        _fail("E003", "higher-ranked bound must be an ast.TypeHigherRanked")
    lifetimes = [_lifetime(item, "binder lifetime") for item in node.lifetimes]
    if not lifetimes:
        _fail("E003", "higher-ranked bound needs at least one lifetime")
    if len(set(lifetimes)) != len(lifetimes):
        _fail("E003", "duplicate lifetime in a higher-ranked binder")
    if not isinstance(node.inner, ast.TypeBoundFn):
        _fail("E001", "higher-ranked inner type must be Fn/FnMut/FnOnce")
    if node.inner.name not in _CALL_TRAITS:
        _fail("E001", f"unsupported higher-ranked call trait {node.inner.name!r}")
    used = [name for name in lifetimes if name in ast.type_display_name(node.inner)]
    missing = [name for name in lifetimes if name not in used]
    if missing:
        _fail("E001", f"higher-ranked binder {tuple(missing)} is not used by the bound")
    return {
        "lifetimes": tuple(lifetimes),
        "inner": node.inner.name,
        "params": tuple(ast.type_display_name(item) for item in node.inner.params),
        "return": ast.type_display_name(node.inner.ret),
        "canonical": ast.type_display_name(node),
        "used": tuple(used),
    }


def found_hrtb_substitute(node: object, mapping: Mapping[str, str]) -> dict[str, Any]:
    """Instantiate a higher-ranked binder with concrete lifetime names."""
    validated = found_hrtb_validate(node)
    raw = _mapping(mapping, "lifetime mapping")
    normalized = {
        _lifetime(key, "mapping key"): _lifetime(value, "mapping value")
        for key, value in raw.items()
    }
    missing = [name for name in validated["lifetimes"] if name not in normalized]
    if missing:
        _fail("E001", f"lifetime mapping is missing {tuple(missing)}")
    # Substitution is textual over the display form, which is exactly the
    # lifetime-bearing syntax accepted by this layer.
    text = ast.type_display_name(node.inner)
    for old, new in normalized.items():
        text = re.sub(rf"{re.escape(old)}(?![A-Za-z0-9_])", new, text)
    if any(name in text for name in validated["lifetimes"]):
        _fail("E001", "a higher-ranked lifetime survived substitution")
    return {
        "type": text,
        "mapping": dict(sorted(normalized.items())),
        "bound": validated["canonical"],
        "substituted": True,
    }


def _alpha_canonical(node: ast.TypeHigherRanked) -> str:
    """Rename binders to ``'0``, ``'1`` ... and return the canonical form."""
    found_hrtb_validate(node)
    mapping = {name: f"'#{index}" for index, name in enumerate(node.lifetimes)}
    text = ast.type_display_name(node)
    for old, new in mapping.items():
        text = re.sub(rf"{re.escape(old)}(?![A-Za-z0-9_])", new, text)
    return text


def found_hrtb_alpha_match(left: object, right: object) -> dict[str, Any]:
    """Compare two higher-ranked bounds up to renaming of their binders."""
    if not isinstance(left, ast.TypeHigherRanked) or not isinstance(
        right, ast.TypeHigherRanked
    ):
        _fail("E003", "alpha matching needs two ast.TypeHigherRanked nodes")
    left_text = _alpha_canonical(left)
    right_text = _alpha_canonical(right)
    return {
        "match": left_text == right_text,
        "left": left_text,
        "right": right_text,
        "left_binders": len(left.lifetimes),
        "right_binders": len(right.lifetimes),
    }


def found_hrtb_check(node: object, *, available: Sequence[str] = ()) -> dict[str, Any]:
    """Validate a bound and reject a binder that shadows a visible lifetime."""
    validated = found_hrtb_validate(node)
    visible = {
        _lifetime(item, "visible lifetime")
        for item in _sequence(available, "available")
    }
    shadowed = [name for name in validated["lifetimes"] if name in visible]
    if shadowed:
        _fail("E001", f"higher-ranked binder shadows {tuple(shadowed)}")
    return {"ok": True, **validated, "available": tuple(sorted(visible))}


def found_hrtb_fingerprint(node: object) -> dict[str, Any]:
    """Hash the alpha-normalized shape of a higher-ranked bound."""
    if not isinstance(node, ast.TypeHigherRanked):
        _fail("E003", "fingerprint needs an ast.TypeHigherRanked")
    canonical = _alpha_canonical(node)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return {
        "sha256": digest,
        "canonical": canonical,
        "binders": len(node.lifetimes),
        "algorithm": "sha256",
    }


# ---------------------------------------------------------------------------
# Generic associated types
# ---------------------------------------------------------------------------


def _gat_params(generics: Sequence[object]) -> list[dict[str, str]]:
    """Normalize GAT generic parameters from AST nodes, names or mappings."""
    result: list[dict[str, str]] = []
    for index, raw in enumerate(_sequence(generics, "GAT generics")):
        if isinstance(raw, ast.GenericParam):
            name, kind = raw.name, raw.kind
        elif isinstance(raw, str):
            name = raw
            kind = "lifetime" if raw.startswith("'") else "type"
        elif isinstance(raw, Mapping):
            name = raw.get("name")
            kind = str(
                raw.get("kind", "lifetime" if str(name).startswith("'") else "type")
            )
        else:
            _fail("E003", f"GAT parameter {index} has unsupported type")
        if kind == "lifetime":
            name = _lifetime(name, "GAT lifetime parameter")
        elif kind == "type":
            name = _identifier(name, "GAT type parameter")
        else:
            _fail("E003", f"GAT parameter {name!r} has unknown kind {kind!r}")
        result.append({"name": name, "kind": kind})
    names = [item["name"] for item in result]
    if len(set(names)) != len(names):
        _fail("E003", "duplicate GAT generic parameter")
    return result


def found_gat_signature(
    name: object, generics: Sequence[object], body: object = None
) -> dict[str, Any]:
    """Build a canonical ``type Item<'a, T>`` signature for a GAT."""
    assoc = _identifier(name, "associated type name")
    params = _gat_params(generics)
    if body is None:
        body_text = None
        canonical = f"type {assoc}"
        if params:
            canonical += "<" + ", ".join(item["name"] for item in params) + ">"
    else:
        body_text = _type_text(body, "associated type body")
        canonical = (
            f"type {assoc}"
            + ("<" + ", ".join(item["name"] for item in params) + ">" if params else "")
            + f" = {body_text}"
        )
    return {
        "name": assoc,
        "params": tuple(item["name"] for item in params),
        "kinds": tuple(item["kind"] for item in params),
        "arity": len(params),
        "body": body_text,
        "canonical": canonical,
    }


def found_gat_substitute(
    signature: Mapping[str, Any], arguments: Mapping[str, str]
) -> dict[str, Any]:
    """Substitute GAT parameters into its body with a total argument map."""
    raw = _mapping(signature, "GAT signature")
    name = _identifier(raw.get("name"), "GAT name")
    params = list(_sequence(raw.get("params", ()), "GAT params"))
    kinds = list(_sequence(raw.get("kinds", ()), "GAT param kinds"))
    body = _text(raw.get("body"), "GAT body")
    if len(params) != len(kinds):
        _fail("E003", "GAT signature has mismatched params and kinds")
    args = _mapping(arguments, "GAT arguments")
    normalized: dict[str, str] = {}
    for param, kind in zip(params, kinds):
        if param not in args:
            _fail("E006", f"missing GAT argument for {param!r}")
        value = args[param]
        normalized[param] = (
            _lifetime(value, f"GAT lifetime {param!r}")
            if kind == "lifetime"
            else _type_text(value, f"GAT type {param!r}")
        )
    text = body
    for param, value in normalized.items():
        text = re.sub(
            rf"(?<![A-Za-z0-9_]){re.escape(param)}(?![A-Za-z0-9_])", value, text
        )
    return {
        "name": name,
        "body": text,
        "arguments": dict(sorted(normalized.items())),
        "canonical": f"type {name} = {text}",
    }


def found_gat_impl_check(
    signature: Mapping[str, Any], impl_generics: Sequence[object], body: object
) -> dict[str, Any]:
    """Require an impl GAT to match the trait's parameter list and provide a body."""
    raw = _mapping(signature, "GAT signature")
    expected = _gat_params(raw.get("params", ()))
    actual = _gat_params(impl_generics)
    expected_names = [item["name"] for item in expected]
    actual_names = [item["name"] for item in actual]
    if expected_names != actual_names:
        _fail(
            "E006",
            f"GAT impl parameters {tuple(actual_names)} do not match {tuple(expected_names)}",
        )
    body_text = _type_text(body, "GAT impl body")
    expected_body = raw.get("body")
    if expected_body is None:
        _fail("E006", f"GAT {raw.get('name')!r} has no body in this impl")
    return {
        "ok": True,
        "name": _identifier(raw.get("name"), "GAT name"),
        "params": tuple(actual_names),
        "body": body_text,
        "trait_body": _type_text(expected_body, "GAT trait body"),
    }


def found_gat_resolve(
    trait_name: object,
    assoc_name: object,
    arguments: Mapping[str, str],
    impls: Sequence[object],
) -> dict[str, Any]:
    """Resolve a parameterized associated type against an impl record."""
    trait = _identifier(trait_name, "trait name")
    assoc = _identifier(assoc_name, "associated type name")
    for index, raw in enumerate(_sequence(impls, "impls")):
        record = _mapping(raw, f"impl {index}")
        if str(record.get("trait")) != trait:
            continue
        associated = _mapping(record.get("associated", {}), "associated types")
        if assoc not in associated:
            continue
        value = associated[assoc]
        if isinstance(value, Mapping):
            declaration = found_gat_signature(
                assoc, value.get("generics", ()), value.get("body")
            )
        else:
            declaration = found_gat_signature(assoc, (), value)
        substituted = found_gat_substitute(declaration, arguments)
        return {
            "found": True,
            "trait": trait,
            "associated": assoc,
            "type": substituted["body"],
            "arguments": substituted["arguments"],
            "code": "",
        }
    return {
        "found": False,
        "trait": trait,
        "associated": assoc,
        "type": None,
        "arguments": {},
        "code": "E006",
    }


def found_gat_fingerprint(signature: Mapping[str, Any]) -> dict[str, Any]:
    """Hash the canonical shape of a GAT signature."""
    raw = _mapping(signature, "GAT signature")
    canonical = _text(raw.get("canonical"), "GAT canonical form")
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return {
        "sha256": digest,
        "canonical": canonical,
        "arity": len(_sequence(raw.get("params", ()), "GAT params")),
        "algorithm": "sha256",
    }


# ---------------------------------------------------------------------------
# Field-level borrow splitting
# ---------------------------------------------------------------------------


def found_field_path(value: object) -> dict[str, Any]:
    """Parse a dotted field place such as ``s.a`` or ``p.0.name``."""
    text = _text(value, "field path")
    if _PATH_RE.fullmatch(text) is None:
        _fail("E003", f"invalid field path {text!r}")
    parts = text.split(".")
    return {
        "canonical": text,
        "root": parts[0],
        "fields": tuple(parts[1:]),
        "depth": len(parts) - 1,
        "is_root": len(parts) == 1,
    }


def _path_conflicts(left: str, right: str) -> bool:
    """Whether two field places overlap (same name or ancestor/descendant)."""
    if left == right:
        return True
    return left.startswith(right + ".") or right.startswith(left + ".")


def _borrow_record(raw: object, index: int) -> dict[str, Any]:
    """Normalize one borrow event from a mapping or a whitespace string."""
    if isinstance(raw, Mapping):
        action = str(raw.get("action", "borrow"))
        path = found_field_path(raw.get("path", raw.get("name")))
        mutable = bool(raw.get("mutable", False))
    elif isinstance(raw, str):
        parts = raw.split()
        if len(parts) < 2:
            _fail("E003", f"borrow event {index} needs an action and a path")
        action, path_text = parts[0], parts[1]
        path = found_field_path(path_text)
        mutable = "mut" in parts
    else:
        _fail("E003", f"borrow event {index} has unsupported type")
    if action not in {"borrow", "release", "read", "write", "move"}:
        _fail("E003", f"borrow event {index} has unknown action {action!r}")
    return {
        "action": action,
        "path": path["canonical"],
        "mutable": mutable,
        "index": index,
    }


def found_borrow_split(borrows: Sequence[object]) -> dict[str, Any]:
    """Check borrow events with field-level disjointness.

    Two mutable borrows of sibling fields are accepted; a borrow of the whole
    struct conflicts with a borrow of any field, and a mutable field borrow
    conflicts with a shared read of the same field.
    """
    events = [
        _borrow_record(raw, index)
        for index, raw in enumerate(_sequence(borrows, "borrows"))
    ]
    active: list[dict[str, Any]] = []
    violations: list[dict[str, str]] = []
    split_paths: set[str] = set()

    def conflict(path: str, mutable: bool, action: str) -> dict[str, Any] | None:
        for held in active:
            if not _path_conflicts(path, held["path"]):
                continue
            if action in {"write", "move"} or mutable or held["mutable"]:
                return held
        return None

    for event in events:
        action, path, mutable = event["action"], event["path"], event["mutable"]
        if action in {"borrow", "read"}:
            held = conflict(path, mutable, action)
            if held is not None:
                violations.append(
                    {
                        "code": "E001",
                        "index": str(event["index"]),
                        "path": path,
                        "held": held["path"],
                        "message": f"{action} of {path} overlaps a borrow of {held['path']}",
                    }
                )
                continue
            if action == "borrow":
                active.append(event)
                split_paths.add(path)
        elif action == "release":
            active = [
                held
                for held in active
                if not (held["path"] == path or held["path"].startswith(path + "."))
            ]
        else:
            held = conflict(path, mutable, action)
            if held is not None:
                violations.append(
                    {
                        "code": "E001",
                        "index": str(event["index"]),
                        "path": path,
                        "held": held["path"],
                        "message": f"{action} of {path} while {held['path']} is borrowed",
                    }
                )
                continue
            active = [
                held for held in active if not _path_conflicts(path, held["path"])
            ]
    return {
        "ok": not violations,
        "violations": tuple(violations),
        "events": len(events),
        "active": tuple(sorted(held["path"] for held in active)),
        "split_paths": tuple(sorted(split_paths)),
        "field_splitting": True,
    }


def found_borrow_regions(paths: Sequence[object]) -> dict[str, Any]:
    """Group field paths into disjoint regions under their root bindings."""
    parsed = [found_field_path(path) for path in _sequence(paths, "paths")]
    roots: dict[str, list[str]] = {}
    for item in parsed:
        roots.setdefault(item["root"], []).append(item["canonical"])
    regions: list[dict[str, Any]] = []
    for root in sorted(roots):
        entries = sorted(set(roots[root]))
        regions.append(
            {
                "root": root,
                "paths": tuple(entries),
                "disjoint": len(
                    {found_field_path(path)["fields"][:1] for path in entries}
                )
                == len(entries),
            }
        )
    return {
        "roots": tuple(sorted(roots)),
        "regions": tuple(regions),
        "count": len(parsed),
    }


def found_borrow_plan(borrows: Sequence[object]) -> dict[str, Any]:
    """Return the deterministic borrow sequence and its split summary."""
    result = found_borrow_split(borrows)
    events = [
        _borrow_record(raw, index)
        for index, raw in enumerate(_sequence(borrows, "borrows"))
    ]
    lines = []
    for event in events:
        suffix = " mut" if event["mutable"] else ""
        lines.append(f"{event['action']} {event['path']}{suffix}")
    return {
        "ok": result["ok"],
        "code": "\n".join(lines),
        "split_paths": result["split_paths"],
        "violations": result["violations"],
        "count": len(lines),
    }
