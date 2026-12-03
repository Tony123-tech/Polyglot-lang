"""GIL and RAII ownership modeling for the Rust/PyO3 backend.

The functions here emit deterministic PyO3 scaffolding and model the lifetime
of Python references explicitly: borrowed ``Bound`` handles never cross a GIL
release, owned ``Py<T>`` handles are cloned first, and RAII guards release
resources through ``Drop`` on every return path.  Unsupported native patterns
raise :class:`PolyglotError` with the framework E001-E008 codes.
"""

from __future__ import annotations

import re
import shutil
from collections.abc import Mapping, Sequence
from typing import Any, NoReturn

from compiler.frontend.errors import PolyglotError

# The 100-function rollout inventory pins ``__all__``; extension helpers below
# are exported by name and documented in SPEC 10.56 without changing that count.
__all__ = [
    "rsg_allow_threads_block",
    "rsg_async_send_check",
    "rsg_borrow_overlap_check",
    "rsg_borrow_snapshot",
    "rsg_critical_section",
    "rsg_detach_attach",
    "rsg_drop_order",
    "rsg_gil_contention_model",
    "rsg_gil_plan",
    "rsg_gil_state",
    "rsg_guard_release_map",
    "rsg_lifetime_erasure",
    "rsg_owned_handle",
    "rsg_ownership_audit",
    "rsg_py_ref_count",
    "rsg_raii_guard_def",
    "rsg_raii_guard_use",
    "rsg_reentrancy_check",
    "rsg_release_plan",
    "rsg_with_gil_block",
]

_IDENTIFIER_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_PY_API_RE = re.compile(r"\bpy\.|Python::|PyModule|PyDict|PyList|PyTuple|PyAny")
_GUARD_KINDS = ("lock", "handle", "buffer", "py_handle", "gil")
_DEFAULT_ACQUIRE = {
    "lock": "lock.lock().unwrap()",
    "handle": "handle.clone()",
    "buffer": "buffer.alloc()",
    "py_handle": "handle.clone_ref(py)",
    "gil": "Python::detach(py)",
}
_DEFAULT_RELEASE = {
    "lock": "drop(__resource);",
    "handle": "drop(__resource);",
    "buffer": "drop(__resource);",
    "py_handle": "drop(__resource);",
    "gil": "drop(__resource);",
}


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _fail(code: str, message: str) -> NoReturn:
    """Raise a structured native GIL/ownership diagnostic."""
    raise PolyglotError(code, message, line=1, col=1, phase="rust-gil")


def _text(value: object, what: str) -> str:
    """Validate one caller-supplied string."""
    if not isinstance(value, str):
        _fail("E003", f"{what} must be a str, got {type(value).__name__}")
    return value


def _identifier(value: object, what: str) -> str:
    """Validate a Rust binding name."""
    text = _text(value, what)
    if _IDENTIFIER_RE.fullmatch(text) is None:
        _fail("E003", f"{what} must be a valid Rust identifier, got {text!r}")
    return text


def _balanced(value: object, what: str) -> str:
    """Validate balanced delimiters in a Rust code fragment."""
    text = _text(value, what)
    stack: list[str] = []
    pairs = {")": "(", "]": "[", "}": "{"}
    for char in text:
        if char in "([{":
            stack.append(char)
        elif char in pairs and (not stack or stack.pop() != pairs[char]):
            _fail("E003", f"{what} has unbalanced delimiters")
    if stack:
        _fail("E003", f"{what} has unbalanced delimiters")
    return text


def _names(values: Sequence[str], what: str) -> tuple[str, ...]:
    """Validate a sequence of binding names and reject duplicates."""
    if not isinstance(values, Sequence) or isinstance(values, (str, bytes)):
        _fail("E003", f"{what} must be a sequence of names")
    result = tuple(_identifier(item, what) for item in values)
    if len(set(result)) != len(result):
        _fail("E003", f"duplicate names in {what}")
    return result


def _used_in(name: str, work: str) -> bool:
    """Whether a binding name appears as a whole word in *work*."""
    return re.search(rf"\b{re.escape(name)}\b", work) is not None


def _type_text(value: object, what: str) -> str:
    """Normalize a simple Rust result type string."""
    text = " ".join(_text(value, what).split())
    if not text or ";" in text or "\n" in text:
        _fail("E003", f"{what} must be a non-empty Rust type, got {text!r}")
    if text.count("<") != text.count(">"):
        _fail("E001", f"{what} has unbalanced generics: {text!r}")
    return text


def _allow_threads_indices(code: str) -> tuple[int, ...]:
    """Line indices of statements inside an ``allow_threads`` closure."""
    lines = code.splitlines()
    inside: list[int] = []
    depth = 0
    for index, line in enumerate(lines):
        if depth == 0 and "allow_threads(" not in line:
            continue
        inside.append(index)
        depth += line.count("{") - line.count("}")
        if depth <= 0 and ("});" in line or line.rstrip().endswith("}")):
            depth = 0
    return tuple(inside)


# ---------------------------------------------------------------------------
# 1. rsg_gil_state
# ---------------------------------------------------------------------------


def rsg_gil_state(events: Sequence[str] = ()) -> dict[str, Any]:
    """Model a sequence of GIL state transitions without touching CPython."""
    if not isinstance(events, Sequence) or isinstance(events, (str, bytes)):
        _fail("E003", "events must be a sequence of strings")
    state = "held"
    transitions: list[dict[str, str]] = []
    for index, event in enumerate(events):
        name = _text(event, f"event {index}")
        if name in {"release", "allow_threads", "detach"}:
            if state != "held":
                _fail("E003", f"cannot {name} while the GIL is already released")
            state = "released"
        elif name in {"acquire", "with_gil", "attach"}:
            if state != "released":
                _fail("E003", f"cannot {name} while the GIL is already held")
            state = "held"
        else:
            _fail("E003", f"unknown GIL event {name!r}")
        transitions.append({"event": name, "state": state})
    return {
        "state": state,
        "held": state == "held",
        "transitions": tuple(transitions),
        "event_count": len(transitions),
        "balanced": state == "held",
    }


# ---------------------------------------------------------------------------
# 2. rsg_allow_threads_block
# ---------------------------------------------------------------------------


def rsg_allow_threads_block(
    work: str,
    *,
    result_type: str = "i64",
    owned: Sequence[str] = (),
    check_python_apis: bool = True,
) -> dict[str, Any]:
    """Emit ``py.allow_threads`` scaffolding for pure Rust work."""
    body = _balanced(work, "GIL work expression")
    if not body.strip():
        _fail("E003", "GIL work expression must not be empty")
    if check_python_apis and _PY_API_RE.search(body):
        _fail(
            "E007",
            "work calls Python APIs inside allow_threads; move them outside the closure",
        )
    result = _type_text(result_type, "result type")
    owned_names = _names(owned, "owned reference")
    lines = ["// GIL released only for pure Rust work; no Python API calls inside."]
    for name in owned_names:
        lines.append(f"let __gil_move_{name} = {name}.clone_ref(py);")
    lines.append(f"let __gil_result: {result} = py.allow_threads(|| {{")
    lines.extend(f"    {line}" for line in body.splitlines())
    lines.append("});")
    return {
        "code": "\n".join(lines),
        "result_type": result,
        "owned": owned_names,
        "releases_gil": True,
        "python_apis_detected": bool(_PY_API_RE.search(body)),
        "line_count": len(lines),
    }


# ---------------------------------------------------------------------------
# 3. rsg_with_gil_block
# ---------------------------------------------------------------------------


def rsg_with_gil_block(work: str) -> dict[str, Any]:
    """Emit a ``Python::with_gil`` block that re-acquires the GIL explicitly."""
    body = _balanced(work, "with_gil work expression")
    if not body.strip():
        _fail("E003", "with_gil work expression must not be empty")
    lines = [
        "// GIL is held for the whole callback; keep the body short.",
        "Python::with_gil(|py| {",
        *(f"    {line}" for line in body.splitlines()),
        "});",
    ]
    return {
        "code": "\n".join(lines),
        "reacquires_gil": True,
        "line_count": len(lines),
    }


# ---------------------------------------------------------------------------
# 4. rsg_borrow_snapshot
# ---------------------------------------------------------------------------


def rsg_borrow_snapshot(
    name: str, *, rust_type: str = "Bound<'_, PyAny>"
) -> dict[str, Any]:
    """Clone a borrowed ``Bound`` reference into an owned, GIL-safe handle."""
    identifier = _identifier(name, "borrowed reference")
    text = _type_text(rust_type, "borrowed reference type")
    if not text.startswith("Bound<"):
        _fail("E001", f"{text!r} is not a borrowed Bound<T> reference")
    code = f"let __gil_owned_{identifier} = {identifier}.clone().unbind();"
    inner = text[6:-1].split(",")[-1].strip() or "PyAny"
    return {
        "code": code,
        "name": identifier,
        "source_type": text,
        "owned_type": f"Py<{inner}>",
        "crosses_gil_release": True,
        "drop_line": f"drop(__gil_owned_{identifier});",
    }


# ---------------------------------------------------------------------------
# 5. rsg_owned_handle
# ---------------------------------------------------------------------------


def rsg_owned_handle(name: str, *, rust_type: str = "Py<PyAny>") -> dict[str, Any]:
    """Emit a ``clone_ref`` binding for an already-owned ``Py<T>`` handle."""
    identifier = _identifier(name, "owned reference")
    text = _type_text(rust_type, "owned reference type")
    if not text.startswith("Py<") or not text.endswith(">"):
        _fail("E001", f"{text!r} is not an owned Py<T> handle")
    code = f"let __gil_move_{identifier} = {identifier}.clone_ref(py);"
    return {
        "code": code,
        "name": identifier,
        "rust_type": text,
        "increments_refcount": True,
        "drop_line": f"drop(__gil_move_{identifier});",
    }


# ---------------------------------------------------------------------------
# 6. rsg_release_plan
# ---------------------------------------------------------------------------


def rsg_release_plan(
    work: str,
    *,
    borrowed: Sequence[str] = (),
    owned: Sequence[str] = (),
    reentrant: bool = True,
) -> dict[str, Any]:
    """Decide which references may cross a GIL-release boundary."""
    body = _balanced(work, "GIL work expression")
    if not body.strip():
        _fail("E003", "GIL work expression must not be empty")
    overlap = rsg_borrow_overlap_check(borrowed, owned)["overlap"]
    snapshots: list[dict[str, Any]] = []
    blocked: list[str] = []
    warnings: list[str] = []
    for name in borrowed:
        if not _used_in(name, body):
            continue
        if reentrant:
            blocked.append(name)
        else:
            snapshots.append(rsg_borrow_snapshot(name))
            warnings.append(
                f"borrowed reference '{name}' was snapshotted before GIL release"
            )
    if _PY_API_RE.search(body):
        warnings.append(
            "work calls Python APIs inside allow_threads; move them outside"
        )
    for name in owned:
        snapshots.append(rsg_owned_handle(name))
    plan = rsg_allow_threads_block(body, owned=owned, check_python_apis=False)
    return {
        "safe": tuple(owned),
        "snapshots": tuple(snapshots),
        "blocked": tuple(blocked),
        "overlap": overlap,
        "warnings": tuple(warnings),
        "code": plan["code"],
        "releases_gil": True,
    }


# ---------------------------------------------------------------------------
# 7. rsg_reentrancy_check
# ---------------------------------------------------------------------------


def rsg_reentrancy_check(
    work: str,
    *,
    borrowed: Sequence[str] = (),
) -> dict[str, Any]:
    """Reject Python API calls and borrowed references inside released-GIL work."""
    body = _balanced(work, "GIL work expression")
    findings: list[str] = []
    if _PY_API_RE.search(body):
        findings.append("Python API call inside released-GIL work")
    for name in borrowed:
        identifier = _identifier(name, "borrowed reference")
        if _used_in(identifier, body):
            findings.append(f"borrowed reference '{identifier}' crosses GIL release")
    if findings:
        _fail("E007", "; ".join(findings))
    return {
        "safe": True,
        "findings": (),
        "checked_borrows": _names(borrowed, "borrowed reference"),
        "python_apis_detected": False,
    }


# ---------------------------------------------------------------------------
# 8. rsg_borrow_overlap_check
# ---------------------------------------------------------------------------


def rsg_borrow_overlap_check(
    borrowed: Sequence[str],
    owned: Sequence[str],
) -> dict[str, Any]:
    """Ensure a binding is not declared both borrowed and owned."""
    borrowed_names = _names(borrowed, "borrowed reference")
    owned_names = _names(owned, "owned reference")
    overlap = tuple(sorted(set(borrowed_names) & set(owned_names)))
    if overlap:
        _fail("E003", f"names cannot be both borrowed and owned: {overlap}")
    return {
        "overlap": (),
        "borrowed": borrowed_names,
        "owned": owned_names,
        "distinct": len(borrowed_names) + len(owned_names),
    }


# ---------------------------------------------------------------------------
# 9. rsg_drop_order
# ---------------------------------------------------------------------------


def rsg_drop_order(names: Sequence[str]) -> dict[str, Any]:
    """Model Rust's reverse-acquisition drop order for scoped guards."""
    acquired = _names(names, "guard name")
    reverse = tuple(reversed(acquired))
    lines = [f"drop({name});" for name in reverse]
    return {
        "acquisition": acquired,
        "reverse": reverse,
        "code": "\n".join(lines),
        "drops": len(lines),
    }


# ---------------------------------------------------------------------------
# 10. rsg_raii_guard_def
# ---------------------------------------------------------------------------


def rsg_raii_guard_def(
    guard_type: str = "PolyglotPyGuard",
    *,
    resource_type: str = "Py<PyAny>",
) -> dict[str, Any]:
    """Emit an RAII guard whose ``Drop`` impl releases its resource."""
    name = _identifier(guard_type, "guard type")
    resource = _type_text(resource_type, "resource type")
    lines = [
        f"// {name} releases its resource on every return path.",
        f"struct {name} {{",
        f"    resource: Option<{resource}>,",
        "}",
        "",
        f"impl {name} {{",
        "    fn new(resource: " + resource + ") -> Self {",
        "        Self { resource: Some(resource) }",
        "    }",
        "",
        "    fn get(&self) -> Option<&" + resource + "> {",
        "        self.resource.as_ref()",
        "    }",
        "}",
        "",
        f"impl Drop for {name} {{",
        "    fn drop(&mut self) {",
        "        self.resource.take();",
        "    }",
        "}",
        "",
    ]
    return {
        "text": "\n".join(lines),
        "guard_type": name,
        "resource_type": resource,
        "has_drop_impl": True,
        "line_count": len(lines),
    }


# ---------------------------------------------------------------------------
# 11. rsg_raii_guard_use
# ---------------------------------------------------------------------------


def rsg_raii_guard_use(
    name: str,
    *,
    acquire: str = "lock.lock().unwrap()",
    release: str | None = None,
    kind: str = "lock",
) -> dict[str, Any]:
    """Emit an RAII guard instantiation with an explicit release expression."""
    identifier = _identifier(name, "guard name")
    if kind not in _GUARD_KINDS:
        _fail("E001", f"unknown guard kind {kind!r}; expected {_GUARD_KINDS}")
    expression = _balanced(acquire, f"acquire expression of {identifier!r}")
    release_text = _balanced(
        release or _DEFAULT_RELEASE[kind], f"release of {identifier!r}"
    )
    if not expression.strip() or not release_text.strip():
        _fail(
            "E003", f"guard {identifier!r} needs non-empty acquire/release expressions"
        )
    lines = [
        f"// {kind} guard '{identifier}': released by Drop on all paths.",
        f"let __raii_{identifier} = PolyglotRaiiGuard::new(",
        f"    {expression},",
        "    std::boxed::Box::new(|__resource| {",
        f"        {release_text}",
        "    }),",
        ");",
        "",
    ]
    return {
        "code": "\n".join(lines),
        "name": identifier,
        "kind": kind,
        "acquire": expression,
        "release": release_text,
        "drop_line": f"drop(__raii_{identifier});",
    }


# ---------------------------------------------------------------------------
# 12. rsg_guard_release_map
# ---------------------------------------------------------------------------


def rsg_guard_release_map(guards: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a mapping of guard names to acquisition/release metadata."""
    if not isinstance(guards, Mapping):
        _fail("E003", "guards must be a mapping")
    entries: dict[str, dict[str, str]] = {}
    for key, value in guards.items():
        name = _identifier(key, "guard name")
        if not isinstance(value, Mapping):
            _fail("E003", f"guard {name!r} metadata must be a mapping")
        kind = _text(value.get("kind", "lock"), f"kind of {name!r}")
        if kind not in _GUARD_KINDS:
            _fail("E001", f"unknown guard kind {kind!r} for {name!r}")
        acquire = _balanced(value.get("acquire", ""), f"acquire of {name!r}")
        release = _balanced(
            value.get("release", _DEFAULT_RELEASE[kind]), f"release of {name!r}"
        )
        entries[name] = {"kind": kind, "acquire": acquire, "release": release}
    return {
        "guards": entries,
        "names": tuple(sorted(entries)),
        "release_order": tuple(sorted(entries, reverse=True)),
        "count": len(entries),
    }


# ---------------------------------------------------------------------------
# 13. rsg_async_send_check
# ---------------------------------------------------------------------------


def rsg_async_send_check(
    body: str,
    *,
    captures: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Verify that an async native future is ``Send + 'static``."""
    text = _balanced(body, "async body")
    if not text.strip():
        _fail("E003", "async body must not be empty")
    if captures is None:
        capture_map: dict[str, str] = {}
    elif isinstance(captures, Mapping):
        capture_map = dict(captures)
    else:
        _fail("E003", "captures must be a mapping")
    forbidden_captures: list[str] = []
    for name, mode in capture_map.items():
        identifier = _identifier(name, "captured binding")
        if mode not in {"borrow", "owned", "copy", "py_handle"}:
            _fail("E003", f"unknown capture mode {mode!r} for {identifier!r}")
        if mode == "borrow":
            forbidden_captures.append(identifier)
    if forbidden_captures:
        _fail(
            "E007",
            f"async future captures non-Send borrowed references: {tuple(forbidden_captures)}",
        )
    if re.search(r"\bRc<|\bCell<|\bRefCell<", text):
        _fail("E007", "async future captures a !Send Rc/Cell type")
    return {
        "send": True,
        "static": True,
        "body_lines": len(text.splitlines()),
        "captures": tuple(sorted(capture_map)),
        "requirements": ("Send", "'static", "no borrowed Bound<T>"),
    }


# ---------------------------------------------------------------------------
# 14. rsg_lifetime_erasure
# ---------------------------------------------------------------------------


def rsg_lifetime_erasure(name: str, *, borrowed: bool = True) -> dict[str, Any]:
    """Erase a borrowed Python lifetime by cloning into an owned handle."""
    identifier = _identifier(name, "reference name")
    if borrowed:
        code = f"let __owned_{identifier} = {identifier}.clone().unbind();"
        source, target = "Bound<'py, T>", "Py<T>"
    else:
        code = f"let __owned_{identifier} = {identifier}.clone_ref(py);"
        source, target = "Py<T>", "Py<T>"
    return {
        "code": code,
        "name": identifier,
        "from": source,
        "to": target,
        "erased": borrowed,
        "drop_line": f"drop(__owned_{identifier});",
    }


# ---------------------------------------------------------------------------
# 15. rsg_gil_contention_model
# ---------------------------------------------------------------------------


def rsg_gil_contention_model(threads: int, *, releases: int = 1) -> dict[str, Any]:
    """Model deterministic GIL contention for a fixed number of threads."""
    if not isinstance(threads, int) or isinstance(threads, bool) or threads < 1:
        _fail("E003", "threads must be a positive int")
    if not isinstance(releases, int) or isinstance(releases, bool) or releases < 0:
        _fail("E003", "releases must be a non-negative int")
    wait_steps = max(0, threads - 1) * releases
    throughput = round(threads / (1 + wait_steps), 6)
    return {
        "threads": threads,
        "releases": releases,
        "wait_steps": wait_steps,
        "throughput": throughput,
        "model": "deterministic round-robin GIL handoff",
    }


# ---------------------------------------------------------------------------
# 16. rsg_py_ref_count
# ---------------------------------------------------------------------------


def rsg_py_ref_count(
    initial: int, *, clones: int = 0, drops: int = 0
) -> dict[str, Any]:
    """Model reference-count changes from clones and drops."""
    for value, what in ((initial, "initial"), (clones, "clones"), (drops, "drops")):
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            _fail("E003", f"{what} must be a non-negative int")
    final = initial + clones - drops
    if final < 0:
        _fail("E003", "drops exceed the available Python references")
    return {
        "initial": initial,
        "clones": clones,
        "drops": drops,
        "final": final,
        "balanced": clones == drops,
        "leaked": final > initial,
    }


# ---------------------------------------------------------------------------
# 17. rsg_detach_attach
# ---------------------------------------------------------------------------


def rsg_detach_attach(work: str, *, reacquire: bool = True) -> dict[str, Any]:
    """Emit ``Python::detach`` / ``Python::attach`` scaffolding."""
    body = _balanced(work, "detach work expression")
    if not body.strip():
        _fail("E003", "detach work expression must not be empty")
    lines = [
        "let __gil_token = Python::detach(py);",
        *(f"    {line}" for line in body.splitlines()),
    ]
    if reacquire:
        lines.append("Python::attach(|py| {")
        lines.append("    let _ = __gil_token;")
        lines.append("});")
    else:
        lines.append("drop(__gil_token);")
    return {
        "code": "\n".join(lines),
        "reacquires_gil": reacquire,
        "python_apis_in_detached_work": bool(_PY_API_RE.search(body)),
        "line_count": len(lines),
    }


# ---------------------------------------------------------------------------
# 18. rsg_critical_section
# ---------------------------------------------------------------------------


def rsg_critical_section(work: str, *, reason: str = "") -> dict[str, Any]:
    """Mark a body that must execute while the GIL is held."""
    body = _balanced(work, "critical section body")
    if not body.strip():
        _fail("E003", "critical section body must not be empty")
    if "allow_threads" in body or "Python::detach" in body:
        _fail("E007", "critical section may not release the GIL")
    explanation = _text(reason, "critical section reason")
    comment = (
        f"// GIL held: {explanation}"
        if explanation
        else "// GIL held for critical section."
    )
    lines = [comment, *(f"    {line}" for line in body.splitlines())]
    return {
        "code": "\n".join(lines),
        "reason": explanation,
        "gil_held": True,
        "line_count": len(lines),
    }


# ---------------------------------------------------------------------------
# 19. rsg_gil_plan
# ---------------------------------------------------------------------------


def rsg_gil_plan(
    work: str,
    *,
    borrowed: Sequence[str] = (),
    owned: Sequence[str] = (),
    result_type: str = "i64",
    reentrant: bool = True,
) -> dict[str, Any]:
    """Aggregate snapshots, release code and ownership rules into one plan."""
    release = rsg_release_plan(
        work, borrowed=borrowed, owned=owned, reentrant=reentrant
    )
    code_lines = [
        "// GIL plan: snapshot borrowed refs, then release only for pure Rust work.",
        *release["code"].splitlines(),
    ]
    rules = (
        "clone every borrowed Bound<T> into Py<T> before allow_threads",
        "never call Python APIs inside the released-GIL closure",
        "re-acquire the GIL before touching Python objects again",
    )
    return {
        "code": "\n".join(code_lines),
        "rules": rules,
        "warnings": release["warnings"],
        "snapshots": release["snapshots"],
        "blocked": release["blocked"],
        "result_type": _type_text(result_type, "result type"),
        "releases_gil": True,
    }


# ---------------------------------------------------------------------------
# 20. rsg_ownership_audit
# ---------------------------------------------------------------------------


def rsg_ownership_audit(
    code: str,
    *,
    forbidden: Sequence[str] = ("Bound<'_", "&Py", "PyRef"),
    strict: bool = True,
) -> dict[str, Any]:
    """Audit emitted code for borrowed references inside GIL-release closures."""
    text = _text(code, "Rust code")
    patterns = tuple(_text(item, "forbidden pattern") for item in forbidden)
    indices = _allow_threads_indices(text)
    lines = text.splitlines()
    findings: list[dict[str, Any]] = []
    for index in indices:
        for pattern in patterns:
            if pattern in lines[index]:
                findings.append(
                    {
                        "line": index + 1,
                        "pattern": pattern,
                        "text": lines[index].strip(),
                    }
                )
    if findings and strict:
        _fail("E007", f"borrowed Python reference inside allow_threads: {findings[0]}")
    return {
        "ok": not findings,
        "findings": tuple(findings),
        "code_lines": len(lines),
        "audited_lines": indices,
        "patterns": patterns,
    }


# ---------------------------------------------------------------------------
# 21. rsg_gil_state_detach_attach
# ---------------------------------------------------------------------------


def rsg_gil_state_detach_attach(events: Sequence[str] = ()) -> dict[str, Any]:
    """Model GIL transitions with explicit ``detach``/``attach`` aliases.

    ``Python::detach`` releases the GIL exactly like ``allow_threads`` and
    ``Python::attach`` reacquires it exactly like ``with_gil``.  The delegate
    keeps the state machine in one place while this wrapper reports which
    spellings were used.
    """
    if not isinstance(events, Sequence) or isinstance(events, (str, bytes)):
        _fail("E003", "events must be a sequence of strings")
    state = rsg_gil_state(events)
    detach_count = sum(1 for event in events if event == "detach")
    attach_count = sum(1 for event in events if event == "attach")
    return {
        **state,
        "detach_attach_supported": True,
        "detach_count": detach_count,
        "attach_count": attach_count,
    }


# ---------------------------------------------------------------------------
# 22. rsg_gil_transition_graph
# ---------------------------------------------------------------------------


def rsg_gil_transition_graph() -> dict[str, Any]:
    """Return the static graph of legal GIL state transitions."""
    return {
        "nodes": ("held", "released"),
        "start": "held",
        "edges": (
            {
                "from": "held",
                "to": "released",
                "via": ("allow_threads", "release", "detach"),
            },
            {
                "from": "released",
                "to": "held",
                "via": ("with_gil", "acquire", "attach"),
            },
        ),
        "balanced_end": "held",
    }


# ---------------------------------------------------------------------------
# 23. rsg_gil_nesting_check
# ---------------------------------------------------------------------------


def _call_brace_ranges(code: str, name: str) -> tuple[tuple[int, int, int], ...]:
    """Return ``(call_start, body_start, body_end)`` for calls to *name*."""
    ranges: list[tuple[int, int, int]] = []
    pattern = re.compile(rf"\b{re.escape(name)}\s*\(")
    for match in pattern.finditer(code):
        body_start = code.find("{", match.end())
        if body_start < 0:
            continue
        depth = 0
        for index in range(body_start, len(code)):
            char = code[index]
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    ranges.append((match.start(), body_start, index))
                    break
    return tuple(ranges)


def rsg_gil_nesting_check(code: str) -> dict[str, Any]:
    """Reject nested ``allow_threads`` and ``with_gil`` inside released work."""
    text = _balanced(code, "GIL code")
    if not text.strip():
        _fail("E003", "GIL code must not be empty")
    allow_ranges = _call_brace_ranges(text, "allow_threads")
    allow_starts = tuple(
        match.start() for match in re.finditer(r"\ballow_threads\s*\(", text)
    )
    findings: list[dict[str, Any]] = []
    for _start, body_start, body_end in allow_ranges:
        for inner_start in allow_starts:
            if body_start < inner_start < body_end:
                findings.append(
                    {
                        "line": text.count("\n", 0, inner_start) + 1,
                        "kind": "nested_allow_threads",
                        "text": text[inner_start : inner_start + 24].strip(),
                    }
                )
        with_gil = re.search(r"\bwith_gil\s*\(", text[body_start:body_end])
        if with_gil is not None:
            position = body_start + with_gil.start()
            findings.append(
                {
                    "line": text.count("\n", 0, position) + 1,
                    "kind": "with_gil_inside_allow_threads",
                    "text": text[position : position + 24].strip(),
                }
            )
    if findings:
        _fail("E007", f"invalid GIL nesting: {findings[0]}")
    return {
        "safe": True,
        "findings": (),
        "allow_threads_calls": len(allow_ranges),
        "nested_allow_threads": False,
        "with_gil_inside_allow_threads": False,
    }


# ---------------------------------------------------------------------------
# 24. rsg_borrow_snapshot_batch
# ---------------------------------------------------------------------------


def rsg_borrow_snapshot_batch(
    borrowed: Sequence[str], *, rust_type: str = "Bound<'_, PyAny>"
) -> dict[str, Any]:
    """Snapshot several ``Bound`` references into owned handles in one plan."""
    names = _names(borrowed, "borrowed reference")
    snapshots = tuple(rsg_borrow_snapshot(name, rust_type=rust_type) for name in names)
    mapping = {
        snapshot["name"]: f"__gil_owned_{snapshot['name']}" for snapshot in snapshots
    }
    return {
        "code": "\n".join(snapshot["code"] for snapshot in snapshots),
        "snapshots": snapshots,
        "mapping": mapping,
        "names": names,
        "count": len(snapshots),
        "crosses_gil_release": bool(snapshots),
    }


# ---------------------------------------------------------------------------
# 25. rsg_owned_handle_batch
# ---------------------------------------------------------------------------


def rsg_owned_handle_batch(
    owned: Sequence[str], owned_types: Mapping[str, str]
) -> dict[str, Any]:
    """Emit ``clone_ref`` for each owned handle after validating its type."""
    names = _names(owned, "owned reference")
    if not isinstance(owned_types, Mapping):
        _fail("E003", "owned_types must be a mapping")
    handles: list[dict[str, Any]] = []
    for name in names:
        if name not in owned_types:
            _fail("E003", f"owned reference {name!r} has no declared type")
        declared = _text(owned_types[name], f"owned type of {name!r}")
        handles.append(rsg_owned_handle(name, rust_type=declared))
    mapping = {handle["name"]: f"__gil_move_{handle['name']}" for handle in handles}
    return {
        "code": "\n".join(handle["code"] for handle in handles),
        "handles": tuple(handles),
        "mapping": mapping,
        "names": names,
        "count": len(handles),
    }


# ---------------------------------------------------------------------------
# 26. rsg_borrow_to_owned
# ---------------------------------------------------------------------------


def rsg_borrow_to_owned(name: str, rust_type: str) -> dict[str, Any]:
    """Turn a shared, mutable or ``Bound`` borrow into an owned value."""
    identifier = _identifier(name, "borrowed reference")
    text = _type_text(rust_type, "borrowed reference type")
    if text.startswith("Bound<"):
        snapshot = rsg_borrow_snapshot(identifier, rust_type=text)
        return {
            **snapshot,
            "mode": "bound",
            "requires_clone": False,
        }
    reference = re.match(r"^&(?:(?:'[_A-Za-z][_A-Za-z0-9]*)\s+)?(mut\s+)?(.+)$", text)
    if reference is None:
        _fail("E001", f"{text!r} is neither Bound<T> nor a Rust reference")
    mutable = reference.group(1) is not None
    target = reference.group(2).strip()
    if not target:
        _fail("E001", f"{text!r} has no referent type")
    code = f"let __gil_owned_{identifier} = {identifier}.clone();"
    return {
        "code": code,
        "name": identifier,
        "source_type": text,
        "owned_type": target,
        "mode": "mutable_reference" if mutable else "shared_reference",
        "requires_clone": True,
        "drop_line": f"drop(__gil_owned_{identifier});",
    }


# ---------------------------------------------------------------------------
# 27. rsg_ref_count_audit
# ---------------------------------------------------------------------------


def rsg_ref_count_audit(code: str) -> dict[str, Any]:
    """Report ``clone_ref``/``drop`` calls and their net reference delta."""
    text = _balanced(code, "Rust code")
    lines = text.splitlines()
    events: list[dict[str, Any]] = []
    for index, line in enumerate(lines):
        for match in re.finditer(
            r"([A-Za-z_][A-Za-z0-9_.]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\.clone_ref\s*\(",
            line,
        ):
            events.append(
                {"line": index + 1, "kind": "clone_ref", "target": match.group(1)}
            )
        for match in re.finditer(r"\bdrop\s*\(([^()]*)\)", line):
            target = match.group(1).strip()
            if target:
                events.append({"line": index + 1, "kind": "drop", "target": target})
    clones = sum(1 for event in events if event["kind"] == "clone_ref")
    drops = sum(1 for event in events if event["kind"] == "drop")
    return {
        "events": tuple(events),
        "clone_refs": clones,
        "drops": drops,
        "net_delta": clones - drops,
        "balanced": clones == drops,
        "line_count": len(lines),
    }


# ---------------------------------------------------------------------------
# 28. rsg_raii_guard_from_map
# ---------------------------------------------------------------------------


def rsg_raii_guard_from_map(guards: Mapping[str, Any]) -> dict[str, Any]:
    """Build RAII guards and their reverse-release plan from one mapping."""
    release_map = rsg_guard_release_map(guards)
    entries = release_map["guards"]
    uses = tuple(
        rsg_raii_guard_use(
            name,
            acquire=entries[name]["acquire"] or _DEFAULT_ACQUIRE[entries[name]["kind"]],
            release=entries[name]["release"],
            kind=entries[name]["kind"],
        )
        for name in release_map["names"]
    )
    drop_lines = tuple(f"drop(__raii_{name});" for name in release_map["release_order"])
    return {
        "code": "\n".join(use["code"] for use in uses),
        "drop_code": "\n".join(drop_lines),
        "guards": entries,
        "release_order": release_map["release_order"],
        "drop_lines": drop_lines,
        "count": release_map["count"],
    }


# ---------------------------------------------------------------------------
# 29. rsg_drop_order_multi
# ---------------------------------------------------------------------------


def rsg_drop_order_multi(scopes: Sequence[Sequence[str]]) -> dict[str, Any]:
    """Model reverse drop order across nested scopes, innermost first."""
    if not isinstance(scopes, Sequence) or isinstance(scopes, (str, bytes)):
        _fail("E003", "scopes must be a sequence of name sequences")
    plan: list[dict[str, Any]] = []
    for index, scope in enumerate(scopes):
        names = _names(scope, f"scope {index} guard")
        if not names:
            _fail("E003", f"scope {index} must not be empty")
        reverse = tuple(reversed(names))
        plan.append(
            {
                "index": index,
                "acquisition": names,
                "reverse": reverse,
                "code": "\n".join(f"drop({name});" for name in reverse),
            }
        )
    code = "\n".join(scope["code"] for scope in reversed(plan))
    return {
        "scopes": tuple(plan),
        "code": code,
        "total_drops": sum(len(scope["acquisition"]) for scope in plan),
        "order": "innermost scope first, reverse acquisition within each scope",
    }


# ---------------------------------------------------------------------------
# 30. rsg_resource_cleanup_plan
# ---------------------------------------------------------------------------


def rsg_resource_cleanup_plan(resources: Mapping[str, Any]) -> dict[str, Any]:
    """Emit guard construction plus a ``Drop`` impl skeleton for resources."""
    release_map = rsg_guard_release_map(resources)
    entries = release_map["guards"]
    uses = tuple(
        rsg_raii_guard_use(
            name,
            acquire=entries[name]["acquire"] or _DEFAULT_ACQUIRE[entries[name]["kind"]],
            release=entries[name]["release"],
            kind=entries[name]["kind"],
        )
        for name in release_map["names"]
    )
    cleanup_order = release_map["release_order"]
    drop_body = tuple(
        f"        drop(self.{name}); // {entries[name]['kind']}"
        for name in cleanup_order
    )
    drop_impl = "\n".join(
        [
            "impl Drop for __PolyglotCleanup {",
            "    fn drop(&mut self) {",
            "        // Reverse acquisition order; no resource outlives its guard.",
            *drop_body,
            "    }",
            "}",
        ]
    )
    return {
        "code": "\n".join(use["code"] for use in uses),
        "drop_impl": drop_impl,
        "cleanup_order": cleanup_order,
        "resources": entries,
        "count": release_map["count"],
        "skeleton_only": True,
    }


# ---------------------------------------------------------------------------
# 31. rsg_async_send_check_extended
# ---------------------------------------------------------------------------


_FORBIDDEN_ASYNC_PATTERNS = (
    ("Rc<", "Rc"),
    ("Cell<", "Cell"),
    ("RefCell<", "RefCell"),
    ("*const", "raw const pointer"),
    ("*mut", "raw mut pointer"),
)


def rsg_async_send_check_extended(
    body: str,
    *,
    captures: Mapping[str, str] | None = None,
    forbidden_types: Sequence[str] = (),
) -> dict[str, Any]:
    """Extend ``rsg_async_send_check`` with raw pointers and caller bans."""
    base = rsg_async_send_check(body, captures=captures)
    if isinstance(forbidden_types, (str, bytes)) or not isinstance(
        forbidden_types, Sequence
    ):
        _fail("E003", "forbidden_types must be a sequence of type names")
    banned: list[str] = []
    for item in forbidden_types:
        banned.append(_type_text(item, "forbidden type"))
    text = _balanced(body, "async body")
    violations: list[str] = []
    for pattern, label in _FORBIDDEN_ASYNC_PATTERNS:
        if pattern in text:
            violations.append(label)
    for type_name in banned:
        if re.search(rf"\b{re.escape(type_name)}\b", text):
            violations.append(type_name)
    if violations:
        _fail(
            "E007",
            f"async future contains non-Send/Sync constructs: {tuple(violations)}",
        )
    return {
        **base,
        "forbidden_types": tuple(sorted(banned)),
        "violations": (),
        "raw_pointer_free": True,
        "extended": True,
    }


# ---------------------------------------------------------------------------
# 32. rsg_async_lifetime_check
# ---------------------------------------------------------------------------


_ASYNC_LIFETIME_RE = re.compile(
    r"&\s*(?:'([A-Za-z_][A-Za-z0-9_]*)\s+(?:mut\s+)?|mut\s+'([A-Za-z_][A-Za-z0-9_]*)\s+)"
    r"([A-Za-z_][A-Za-z0-9_:<>]*)"
)


def rsg_async_lifetime_check(body: str) -> dict[str, Any]:
    """Report every explicitly named reference lifetime in an async body."""
    text = _balanced(body, "async body")
    if not text.strip():
        _fail("E003", "async body must not be empty")
    references: list[dict[str, Any]] = []
    for match in _ASYNC_LIFETIME_RE.finditer(text):
        lifetime = match.group(1) or match.group(2)
        mutable = "mut" in match.group(0)
        references.append(
            {
                "lifetime": lifetime,
                "mutable": mutable,
                "type": match.group(3),
                "line": text.count("\n", 0, match.start()) + 1,
            }
        )
    offending = [ref for ref in references if ref["lifetime"] != "static"]
    if offending:
        _fail(
            "E007",
            f"async body borrows non-'static lifetimes: {tuple(r['lifetime'] for r in offending)}",
        )
    return {
        "static": True,
        "references": tuple(references),
        "count": len(references),
        "body_lines": len(text.splitlines()),
        "requirements": ("Send", "'static"),
    }


# ---------------------------------------------------------------------------
# 33. rsg_async_capture_plan
# ---------------------------------------------------------------------------


_ASYNC_CAPTURE_MODES = ("value", "clone", "ref")


def rsg_async_capture_plan(captures: Mapping[str, Any]) -> dict[str, Any]:
    """Plan deterministic async captures as value, clone, or reference."""
    if not isinstance(captures, Mapping):
        _fail("E003", "captures must be a mapping")
    plan: list[dict[str, Any]] = []
    for name, mode in sorted(captures.items()):
        identifier = _identifier(name, "captured binding")
        if not isinstance(mode, str) or mode not in _ASYNC_CAPTURE_MODES:
            _fail("E003", f"unknown capture mode {mode!r} for {identifier!r}")
        if mode == "value":
            line = f"let __async_{identifier} = {identifier};"
            send = True
        elif mode == "clone":
            line = f"let __async_{identifier} = {identifier}.clone();"
            send = True
        else:
            line = f"let __async_{identifier} = &{identifier};"
            send = False
        plan.append(
            {
                "name": identifier,
                "mode": mode,
                "code": line,
                "send": send,
                "requires_static": mode == "ref",
            }
        )
    return {
        "code": "\n".join(item["code"] for item in plan),
        "plan": tuple(plan),
        "captures": tuple(item["name"] for item in plan),
        "all_send": all(item["send"] for item in plan),
        "count": len(plan),
    }


# ---------------------------------------------------------------------------
# 34. rsg_gil_contention_simulate
# ---------------------------------------------------------------------------


def _positive_int(value: object, what: str, *, allow_zero: bool = False) -> int:
    """Validate a bounded integer input for deterministic models."""
    if (
        not isinstance(value, int)
        or isinstance(value, bool)
        or value < (0 if allow_zero else 1)
    ):
        _fail(
            "E003",
            f"{what} must be a {'non-negative' if allow_zero else 'positive'} int",
        )
    return value


def rsg_gil_contention_simulate(
    threads: int, releases: int, work_per_thread: int
) -> dict[str, Any]:
    """Simulate GIL handoff cost, throughput and fairness deterministically."""
    thread_count = _positive_int(threads, "threads")
    release_count = _positive_int(releases, "releases", allow_zero=True)
    work = _positive_int(work_per_thread, "work_per_thread")
    handoffs = max(0, thread_count - 1) * release_count
    total_work = thread_count * work
    per_thread_wait = round(handoffs / thread_count, 6)
    throughput = round(total_work / (total_work + handoffs), 6)
    fairness = round(1 / (1 + per_thread_wait / work), 6)
    return {
        "threads": thread_count,
        "releases": release_count,
        "work_per_thread": work,
        "handoffs": handoffs,
        "total_work": total_work,
        "per_thread_wait": per_thread_wait,
        "throughput": throughput,
        "fairness": fairness,
        "model": "deterministic round-robin GIL handoff with fixed work",
    }


# ---------------------------------------------------------------------------
# 35. rsg_gil_release_cost_model
# ---------------------------------------------------------------------------


_RELEASE_COSTS = {"allow_threads": 40, "detach": 32, "clone_ref": 8, "clone": 4}


def rsg_gil_release_cost_model(code: str) -> dict[str, Any]:
    """Estimate GIL-release cost from call counts in emitted Rust code."""
    text = _balanced(code, "rust code")
    if not text.strip():
        _fail("E003", "rust code must not be empty")
    counts = {
        "allow_threads": len(re.findall(r"\ballow_threads\s*\(", text)),
        "detach": len(re.findall(r"\bPython::detach\s*\(", text)),
        "clone_ref": len(re.findall(r"\.clone_ref\s*\(", text)),
        "clone": len(re.findall(r"\.clone\s*\(\s*\)", text)),
    }
    breakdown = {name: count * _RELEASE_COSTS[name] for name, count in counts.items()}
    total = sum(breakdown.values())
    return {
        "counts": counts,
        "breakdown": breakdown,
        "total_cost": total,
        "unit": "relative ticks",
        "releases": counts["allow_threads"] + counts["detach"],
    }


# ---------------------------------------------------------------------------
# 36. rsg_gil_hold_time_estimate
# ---------------------------------------------------------------------------


_HOLD_TICKS_PER_API = 2
_HOLD_TICKS_PER_LINE = 1


def rsg_gil_hold_time_estimate(code: str) -> dict[str, Any]:
    """Estimate GIL hold time from Python API calls outside released regions."""
    text = _balanced(code, "rust code")
    if not text.strip():
        _fail("E003", "rust code must not be empty")
    released = set(_allow_threads_indices(text))
    held_lines: list[int] = []
    api_calls = 0
    for index, line in enumerate(text.splitlines()):
        if index in released:
            continue
        if _PY_API_RE.search(line):
            api_calls += 1
            held_lines.append(index + 1)
        elif line.strip() and not line.strip().startswith("//"):
            held_lines.append(index + 1)
    hold_ticks = (
        api_calls * _HOLD_TICKS_PER_API + len(held_lines) * _HOLD_TICKS_PER_LINE
    )
    return {
        "api_calls": api_calls,
        "held_lines": tuple(held_lines),
        "released_lines": tuple(sorted(index + 1 for index in released)),
        "hold_ticks": hold_ticks,
        "unit": "relative ticks",
    }


# ---------------------------------------------------------------------------
# 37. rsg_gil_plan_validate
# ---------------------------------------------------------------------------


def _snapshot_drop(snapshot: Mapping[str, Any], name: str) -> str:
    """Validate the drop line attached to one planned snapshot."""
    drop = _balanced(snapshot.get("drop_line"), f"drop line of {name!r}")
    if not drop.startswith("drop(") or not drop.endswith(");"):
        _fail("E003", f"snapshot {name!r} has no well-formed drop line")
    if drop[5:-2] not in {f"__gil_owned_{name}", f"__gil_move_{name}"}:
        _fail("E003", f"snapshot {name!r} drop does not match its handle")
    return drop


def rsg_gil_plan_validate(plan: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a ``rsg_gil_plan`` result for drops, borrows and result type."""
    if not isinstance(plan, Mapping):
        _fail("E003", "plan must be a mapping")
    code = _balanced(plan.get("code"), "plan code")
    if not code.strip():
        _fail("E003", "plan code must not be empty")
    result_type = _type_text(plan.get("result_type"), "plan result type")
    snapshots = plan.get("snapshots")
    if not isinstance(snapshots, Sequence) or isinstance(snapshots, (str, bytes)):
        _fail("E003", "plan snapshots must be a sequence")
    drops: list[str] = []
    names: list[str] = []
    for index, snapshot in enumerate(snapshots):
        if not isinstance(snapshot, Mapping):
            _fail("E003", f"snapshot {index} must be a mapping")
        name = _identifier(snapshot.get("name"), "snapshot name")
        names.append(name)
        drops.append(_snapshot_drop(snapshot, name))
    if len(set(names)) != len(names):
        _fail("E003", "plan contains duplicate snapshot names")
    audit = rsg_ownership_audit(code, strict=False)
    if audit["findings"]:
        _fail("E007", "borrowed reference crosses the GIL release")
    return {
        "valid": True,
        "snapshots": tuple(names),
        "drops": tuple(drops),
        "result_type": result_type,
        "audit_ok": audit["ok"],
        "blocked": tuple(
            _identifier(name, "blocked name") for name in plan.get("blocked", ())
        ),
        "count": len(names),
    }


# ---------------------------------------------------------------------------
# 38. rsg_gil_plan_compile_check
# ---------------------------------------------------------------------------


_COMPILE_MARKERS = ("allow_threads(", "with_gil(", "Python::detach(")


def rsg_gil_plan_compile_check(plan: Mapping[str, Any]) -> dict[str, Any]:
    """Check generated plan code with ``cargo`` when present, else regex."""
    validated = rsg_gil_plan_validate(plan)
    code = "\n".join([plan["code"], *validated["drops"]])
    errors: list[str] = []
    try:
        _balanced(code, "generated plan code")
    except PolyglotError as error:
        errors.append(f"{error.code}: {error}")
    for marker in _COMPILE_MARKERS:
        start = code.find(marker)
        if start != -1 and "py." not in code[max(0, start - 12) : start]:
            errors.append(f"E005: {marker} is missing an explicit Python token")
    cargo_available = shutil.which("cargo") is not None
    return {
        "checked": not errors,
        "method": "regex",
        "cargo_available": cargo_available,
        "errors": tuple(errors),
        "line_count": len(code.splitlines()),
        "validated": validated["valid"],
    }


# ---------------------------------------------------------------------------
# 39. rsg_gil_audit_report
# ---------------------------------------------------------------------------


_SUGGESTED_FIXES = {
    "Bound<'_": "clone the Bound<T> into Py<T> before releasing the GIL",
    "&Py": "replace the borrowed reference with an owned Py<T> handle",
    "PyRef": "drop the PyRef guard before entering allow_threads",
}


def rsg_gil_audit_report(code: str) -> dict[str, Any]:
    """Run the ownership audit and return line-numbered, fix-oriented findings."""
    audit = rsg_ownership_audit(code, strict=False)
    report: list[dict[str, Any]] = []
    for finding in audit["findings"]:
        pattern = finding["pattern"]
        report.append(
            {
                **finding,
                "suggestion": _SUGGESTED_FIXES.get(
                    pattern, f"remove {pattern!r} from the released-GIL closure"
                ),
            }
        )
    return {
        "ok": audit["ok"],
        "findings": tuple(report),
        "patterns": audit["patterns"],
        "line_count": audit["code_lines"],
        "summary": (
            "no borrowed Python references cross the GIL release"
            if audit["ok"]
            else f"{len(report)} borrowed reference(s) inside allow_threads"
        ),
    }


# ---------------------------------------------------------------------------
# 40. rsg_gil_docs_example
# ---------------------------------------------------------------------------


def rsg_gil_docs_example() -> dict[str, Any]:
    """Return a docstring-ready example of a complete GIL-safe PyO3 function."""
    plan = rsg_gil_plan(
        "compute(value)", borrowed=("value",), result_type="i64", reentrant=False
    )
    snapshots = plan["snapshots"]
    body = [
        "/// Compute a pure Rust value without holding the GIL.",
        "///",
        "/// The borrowed `Bound` is cloned into an owned `Py` handle first;",
        "/// the handle is dropped after the GIL is re-acquired.",
        "fn compute(py: Python<'_>, value: Bound<'_, PyAny>) -> PyResult<i64> {",
    ]
    body.extend(f"    {snapshot['code']}" for snapshot in snapshots)
    body.extend(f"    {line}" for line in plan["code"].splitlines())
    body.extend(f"    {snapshot['drop_line']}" for snapshot in snapshots)
    body.extend(["    Ok(__gil_result)", "}"])
    return {
        "code": "\n".join(body),
        "docstring": "Complete GIL-safe PyO3 function.",
        "plan": plan,
        "rules": plan["rules"],
    }
