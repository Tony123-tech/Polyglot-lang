"""One-way include expansion for polyglot-lang (M6)."""

from __future__ import annotations

import difflib
import warnings
from pathlib import Path

from compiler.analysis.array_lengths import check_array_lengths
from compiler.analysis.builtin_macros import expand_builtin_macros
from compiler.analysis.bytes import expand_byte_strings
from compiler.analysis.cfg import filter_items
from compiler.analysis.const_fold import fold_constants
from compiler.analysis.interpolation import expand_inline_args
from compiler.analysis.lock_order import check_lock_order
from compiler.analysis.namespacing import apply_namespaces
from compiler.analysis.region_gc import check_gc_lowering, check_region_gc
from compiler.analysis.visibility import check_struct_fields, check_visibility
from compiler.core.ast_nodes import (
    ImportDecl,
    IncludeDecl,
    Item,
    ModDecl,
    Program,
    UseDecl,
)
from compiler.core.lexer import lex
from compiler.core.parser import parse


class IncludeError(Exception):
    """Base class for include-related errors with five-line formatting."""

    code = ""

    def __init__(
        self,
        message: str,
        reason: str,
        help_text: str,
        note: str,
        line: int,
        col: int,
        source_path: Path | None = None,
        span: tuple[int, int] | None = None,
    ) -> None:
        self.message = message
        self.reason = reason
        self.help_text = help_text
        self.note = note
        self.line = line
        self.col = col
        self.source_path = source_path
        self.span = span
        super().__init__(self.format())

    def format(self) -> str:
        prefix = f"error[{self.code}]: " if self.code else "error: "
        loc = f"at: line {self.line}, column {self.col}"
        if self.span is not None:
            loc += f" (span {self.span[0]}..{self.span[1]})"
        if self.source_path is not None:
            loc += f" in {self.source_path}"
        return (
            f"{prefix}{self.message}\n"
            f"  reason: {self.reason}\n"
            f"  help: {self.help_text}\n"
            f"  note: {self.note}\n"
            f"  {loc}"
        )

    def __str__(self) -> str:
        return self.format()


class IncludeCycleError(IncludeError):
    code = "E005"


class IncludeNotFoundError(IncludeError):
    code = "E006"


STDLIB_DIR = Path(__file__).resolve().parents[2] / "stdlib"
_STD_PREFIX = "std:"


def is_std_include(raw: str) -> bool:
    """Return True when an include path names a built-in standard library module."""
    return raw.startswith(_STD_PREFIX)


def resolve_std_include(raw: str) -> Path:
    """Resolve ``std:<name>`` to a file inside the bundled ``stdlib/`` directory.

    The name is always interpreted relative to :data:`STDLIB_DIR` and must stay
    inside it. Traversal, absolute paths, and missing modules raise
    :class:`IncludeNotFoundError` (E006).
    """
    name = raw[len(_STD_PREFIX) :]
    root = STDLIB_DIR.resolve()

    def reject(reason: str, help_text: str) -> IncludeNotFoundError:
        return IncludeNotFoundError(
            f"std include not found: {raw}",
            reason,
            help_text,
            f"stdlib root: {root}",
            1,
            1,
        )

    if not name:
        raise reject(
            "empty std module name",
            'write an include such as include!("std:math");',
        )
    if "\x00" in name:
        raise reject(
            "std module name contains a NUL byte",
            "use a module name such as math or numpy",
        )

    relative = Path(name)
    if relative.is_absolute():
        raise reject(
            "std include paths are relative to the bundled stdlib directory",
            "remove the leading path separator",
        )

    target = relative if name.endswith(".poly") else Path(f"{name}.poly")
    candidate = (root / target).resolve()
    if not candidate.is_relative_to(root):
        raise reject(
            "std include escapes the bundled stdlib directory",
            "use a plain module name such as math or numpy",
        )
    if not candidate.is_file():
        raise reject(
            f"missing std module: {name}",
            "check the module name; stdlib modules live under stdlib/",
        )
    return candidate


INSTALLED_LIB_DIR = Path.home() / ".polyglot" / "lib"


def _module_files(name: str) -> list[Path]:
    """Candidate files for a bare module name."""
    return [Path(f"{name}.poly"), Path(name) / "index.poly"]


def _search_roots(importer_dir: Path) -> list[Path]:
    """Local project first, then installed libraries, then the bundled stdlib."""
    return [importer_dir, INSTALLED_LIB_DIR, STDLIB_DIR]


def _available_module_names(root: Path) -> set[str]:
    names: set[str] = set()
    if not root.is_dir():
        return names
    for entry in root.iterdir():
        if entry.is_file() and entry.suffix == ".poly":
            names.add(entry.stem)
        elif entry.is_dir() and (entry / "index.poly").is_file():
            names.add(entry.name)
    return names


def _suggest_module(name: str, importer_dir: Path) -> list[str]:
    available: set[str] = set()
    for root in _search_roots(importer_dir):
        available |= _available_module_names(root)
    return difflib.get_close_matches(name, sorted(available), n=3, cutoff=0.6)


def resolve_import(name: str, explicit_file: bool, importer_dir: Path) -> Path:
    """Resolve an ``import`` target, favouring the importing project.

    A bare name looks for ``name.poly`` and ``name/index.poly``; an explicit
    ``name.poly`` is looked up as that file first. The first root that has a
    candidate wins; if a later root also has the same module, a shadow warning
    names both, because "which one am I using" is the question a reader asks.
    """
    roots = _search_roots(importer_dir)
    candidates = [Path(f"{name}.poly")] if explicit_file else _module_files(name)
    chosen: Path | None = None
    shadowed: tuple[Path, Path] | None = None
    for root in roots:
        for candidate in candidates:
            path = root / candidate
            if not path.is_file():
                continue
            if chosen is None:
                chosen = path
            elif path.resolve() != chosen.resolve():
                shadowed = (path, root)
            break
    if chosen is None:
        suggestions = _suggest_module(Path(name).stem, importer_dir)
        hint = (
            f"did you mean `{suggestions[0]}`?"
            if suggestions
            else "check the module name or add the file to the project"
        )
        raise ImportNotFoundError(
            f"import not found: {name}",
            f"no module named {name} in the project, installed libraries, or stdlib",
            hint,
            "searched: project directory, ~/.polyglot/lib, stdlib",
            1,
            1,
            importer_dir,
        )
    if shadowed is not None:
        warnings.warn(
            f"import `{name}` resolves to {chosen} and shadows {shadowed[0]}",
            UserWarning,
            stacklevel=3,
        )
    return chosen


class ImportNotFoundError(IncludeNotFoundError):
    """E006 raised when an ``import`` name resolves nowhere."""


def _read_source(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _wrap_include_error(
    error: IncludeError,
    item: IncludeDecl,
    source: Path,
) -> IncludeError:
    cls = type(error)
    return cls(
        error.message,
        error.reason,
        error.help_text,
        error.note,
        item.line,
        item.col,
        source,
        span=getattr(item, "span", None),
    )


def _resolve_include_path(item: IncludeDecl, abs_path: Path) -> tuple[Path, bool]:
    """Return the resolved include target and whether it is a std module."""
    if is_std_include(item.path):
        return resolve_std_include(item.path), True
    include_path = Path(item.path)
    if not include_path.is_absolute():
        include_path = abs_path.parent / include_path
    return include_path, False


def _module_origin(path: Path) -> str:
    """Every file is its own module, stdlib included."""
    return str(path)


def _is_stdlib_path(path: Path) -> bool:
    """True when *path* is inside the bundled stdlib directory."""
    try:
        path.resolve().relative_to(STDLIB_DIR.resolve())
    except ValueError:
        return False
    return True


def _expand_items(
    items: list[Item],
    abs_path: Path,
    stack: list[Path],
    std_included: set[Path],
    merged_lines: dict,
    modules: dict[int, str],
) -> list[Item]:
    """Expand includes and imports in item order, sharing the cycle stack."""
    expanded: list[Item] = []
    for item in items:
        if isinstance(item, IncludeDecl):
            try:
                include_path, is_std = _resolve_include_path(item, abs_path)
            except IncludeNotFoundError as e:
                raise _wrap_include_error(e, item, abs_path) from e
            if is_std and include_path in std_included:
                continue
            try:
                included = load_program(
                    include_path,
                    _stack=stack,
                    _std_included=std_included,
                )
            except IncludeCycleError as e:
                if (
                    e.line == 1
                    and e.col == 1
                    and e.source_path
                    in (
                        None,
                        abs_path,
                        Path(include_path).resolve(),
                    )
                ):
                    raise _wrap_include_error(e, item, abs_path) from e
                raise
            except IncludeNotFoundError as e:
                raise _wrap_include_error(e, item, abs_path) from e
            if is_std:
                std_included.add(include_path)
            expanded.extend(included.items)
            modules.update(included.modules)
            # include! is textual splicing: the included file's own items take the
            # includer's origin, so `a.poly` including `b.poly` is one module.
            # Items that came from a module `b.poly` itself included keep theirs:
            # `include!("std:http_client")` must not relabel `http_connection`'s
            # functions as `http_client`'s, or `http_connection::name` stops
            # resolving for a program that only included the client.
            own_origin = _module_origin(Path(include_path).resolve())
            includer_origin = _module_origin(abs_path)
            for spliced in included.items:
                if modules.get(id(spliced)) == own_origin:
                    modules[id(spliced)] = includer_origin
            merged_lines.update(included.source_lines)
            continue
        if isinstance(item, ModDecl) and item.items is None:
            imported_path = resolve_import(item.name, False, abs_path.parent)
            try:
                imported = load_program(
                    imported_path,
                    _stack=stack,
                    _std_included=std_included,
                )
            except IncludeCycleError as e:
                if (
                    e.line == 1
                    and e.col == 1
                    and e.source_path
                    in (
                        None,
                        abs_path,
                        Path(imported_path).resolve(),
                    )
                ):
                    raise _wrap_include_error(e, item, abs_path) from e
                raise
            except IncludeNotFoundError as e:
                raise _wrap_include_error(e, item, abs_path) from e
            expanded.extend(imported.items)
            # `mod shapes;` may resolve to `shapes/index.poly`; the module is
            # named after the declaration, not the file stem.
            source = str(Path(imported_path).resolve())
            display = str(Path(imported_path).parent / f"{item.name}.poly")
            for key, origin in imported.modules.items():
                modules[key] = display if origin == source else origin
            merged_lines.update(imported.source_lines)
            continue
        if isinstance(item, ImportDecl):
            imported_path = resolve_import(
                item.name,
                item.explicit_file,
                abs_path.parent,
            )
            try:
                imported = load_program(
                    imported_path,
                    _stack=stack,
                    _std_included=std_included,
                )
            except IncludeCycleError as e:
                if (
                    e.line == 1
                    and e.col == 1
                    and e.source_path
                    in (
                        None,
                        abs_path,
                        Path(imported_path).resolve(),
                    )
                ):
                    raise _wrap_include_error(e, item, abs_path) from e
                raise
            except IncludeNotFoundError as e:
                raise _wrap_include_error(e, item, abs_path) from e
            expanded.extend(imported.items)
            modules.update(imported.modules)
            merged_lines.update(imported.source_lines)
            continue
        if isinstance(item, UseDecl):
            # `pub use inner::answer;` re-exports a name from a module the
            # current file never imported directly. Resolve the head as a
            # module when a matching source file exists, so a facade module
            # can pull its own dependency into the flattened tree (Tier 2.7).
            segments = item.path.split("::")
            if len(segments) >= 2 and segments[0] not in {"self", "super"}:
                try:
                    used_path = resolve_import(segments[0], False, abs_path.parent)
                except IncludeNotFoundError:
                    used_path = None
                if used_path is not None and Path(used_path).exists():
                    try:
                        used = load_program(
                            used_path,
                            _stack=stack,
                            _std_included=std_included,
                        )
                    except IncludeCycleError as e:
                        if (
                            e.line == 1
                            and e.col == 1
                            and e.source_path
                            in (
                                None,
                                abs_path,
                                Path(used_path).resolve(),
                            )
                        ):
                            raise _wrap_include_error(e, item, abs_path) from e
                        raise
                    expanded.extend(used.items)
                    modules.update(used.modules)
                    merged_lines.update(used.source_lines)
        modules[id(item)] = _module_origin(abs_path)
        if _is_stdlib_path(abs_path):
            item.from_stdlib = True
        expanded.append(item)
    return expanded


def load_program(
    path: str | Path,
    *,
    _stack: list[Path] | None = None,
    _std_included: set[Path] | None = None,
) -> Program:
    """Parse and expand includes starting from a file path."""
    abs_path = Path(path).expanduser().resolve()
    stack = list(_stack or [])
    std_included = set() if _std_included is None else _std_included
    for i, seen in enumerate(stack):
        if seen == abs_path:
            chain = " -> ".join(str(p) for p in stack[i:] + [abs_path])
            source = stack[-1] if stack else abs_path
            raise IncludeCycleError(
                f"cyclic include detected: {chain}",
                f"include cycle: {chain}",
                "break the include cycle so each file is included at most once",
                f"include chain: {chain}",
                1,
                1,
                source,
            )

    if not abs_path.exists() or not abs_path.is_file():
        parent = stack[-1] if stack else None
        reason = (
            f"missing include target: {abs_path}"
            if not abs_path.exists()
            else f"include target is not a regular file: {abs_path}"
        )
        raise IncludeNotFoundError(
            f"include file not found: {abs_path}"
            if not abs_path.exists()
            else f"include target is not a file: {abs_path}",
            reason,
            "check that the include path exists, is a regular file, and is readable",
            f"resolved path: {abs_path}",
            1,
            1,
            parent,
        )

    try:
        source = _read_source(abs_path)
    except OSError as error:
        parent = stack[-1] if stack else None
        raise IncludeNotFoundError(
            f"include file cannot be read: {abs_path}",
            f"unreadable include target: {error}",
            "check that the include path exists, is a regular file, and is readable",
            f"resolved path: {abs_path}",
            1,
            1,
            parent,
        ) from error
    program = expand_byte_strings(expand_inline_args(parse(lex(source))))
    program = fold_constants(
        filter_items(expand_builtin_macros(program, file=abs_path))
    )
    merged_lines = dict(program.source_lines)
    next_stack = stack + [abs_path]
    modules: dict[int, str] = {}
    expanded_items = _expand_items(
        program.items,
        abs_path,
        next_stack,
        std_included,
        merged_lines,
        modules,
    )
    check_visibility(expanded_items, modules)
    check_struct_fields(expanded_items, modules)
    check_lock_order(expanded_items)
    check_region_gc(expanded_items)
    check_gc_lowering(expanded_items)
    symbols: dict[str, str] = {}
    if _stack is None:
        expanded_items, modules, symbols = apply_namespaces(
            expanded_items, modules, abs_path
        )

    loaded = check_array_lengths(
        Program(
            program.line,
            program.col,
            expanded_items,
            merged_lines,
            modules,
            symbols,
            span=program.span,
            cfg_dropped=frozenset(getattr(program, "cfg_dropped", ())),
        )
    )
    from compiler.analysis.definite_assignment import check_definite_assignment

    check_definite_assignment(loaded, source=str(abs_path))
    return loaded


def expand_includes(
    program: Program,
    source_path: str | Path,
    *,
    _std_included: set[Path] | None = None,
) -> Program:
    """Expand IncludeDecl items in an already-parsed program."""
    abs_path = Path(source_path).expanduser().resolve()
    program = fold_constants(
        filter_items(expand_builtin_macros(program, file=abs_path))
    )
    merged_lines = dict(program.source_lines)
    std_included = set() if _std_included is None else _std_included
    modules: dict[int, str] = {}
    expanded_items = _expand_items(
        program.items,
        abs_path,
        [abs_path],
        std_included,
        merged_lines,
        modules,
    )
    check_visibility(expanded_items, modules)
    check_struct_fields(expanded_items, modules)
    check_lock_order(expanded_items)
    expanded_items, modules, symbols = apply_namespaces(
        expanded_items, modules, abs_path
    )
    return check_array_lengths(
        Program(
            program.line,
            program.col,
            expanded_items,
            merged_lines,
            modules,
            symbols,
            span=program.span,
            cfg_dropped=frozenset(getattr(program, "cfg_dropped", ())),
        )
    )
