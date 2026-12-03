"""Workspace manifests: a directory that names its members.

A single `.poly` file composes with `include!`/`import`/`mod`, but a *project*
had no way to say which files belong together, so `polyglot new --workspace`
could only have created folders that nothing read. This module gives that
folder a contract: `polyglot.toml` at the root lists members, each member has
its own `polyglot.toml` naming a package and an entry file, and the
`polyglot workspace` commands read both.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from _compat import toml as tomllib

MANIFEST = "polyglot.toml"
DEFAULT_ENTRY = "src/main.poly"


class ManifestError(Exception):
    """A manifest is missing, malformed, or points at something absent."""


@dataclass(frozen=True)
class Member:
    name: str
    entry: Path


@dataclass(frozen=True)
class Workspace:
    root: Path
    members: list[Member]


def manifest_path(root: Path) -> Path:
    target = Path(root)
    if target.is_dir() or target.name != MANIFEST:
        return target / MANIFEST
    return target


def _read_toml(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ManifestError(f"{path} does not exist") from None
    except tomllib.TOMLDecodeError as error:
        raise ManifestError(f"{path}: {error}") from None


def load(root: Path) -> Workspace:
    path = manifest_path(root)
    data = _read_toml(path)
    table = data.get("workspace")
    if not isinstance(table, dict):
        raise ManifestError(f"{path}: expected a [workspace] table")
    names = table.get("members")
    if not isinstance(names, list) or not names:
        raise ManifestError(f"{path}: [workspace] members must be a non-empty list")
    if any(not isinstance(name, str) or not name.strip() for name in names):
        raise ManifestError(f"{path}: every member must be a non-empty string")
    if len(set(names)) != len(names):
        raise ManifestError(f"{path}: duplicate member in [workspace] members")

    members: list[Member] = []
    for name in names:
        directory = path.parent / name
        if not directory.is_dir():
            raise ManifestError(f"{path}: member '{name}' is not a directory")
        member_manifest = directory / MANIFEST
        if member_manifest.is_file():
            package = _read_toml(member_manifest).get("package")
            if not isinstance(package, dict):
                raise ManifestError(f"{member_manifest}: expected a [package] table")
            package_name = package.get("name", name)
            entry = package.get("entry", DEFAULT_ENTRY)
            if not isinstance(package_name, str) or not package_name.strip():
                raise ManifestError(f"{member_manifest}: package name must be a string")
            if not isinstance(entry, str) or not entry.strip():
                raise ManifestError(
                    f"{member_manifest}: package entry must be a string"
                )
        else:
            package_name, entry = name, DEFAULT_ENTRY
        entry_path = directory / entry
        if not entry_path.is_file():
            raise ManifestError(
                f"{path}: member '{name}' has no entry file at {entry_path}"
            )
        members.append(Member(package_name.strip(), entry_path))
    if len({member.name for member in members}) != len(members):
        raise ManifestError(f"{path}: two members share a package name")
    return Workspace(path.parent, members)


def scaffold(root: Path) -> list[Member]:
    """Write a two-member workspace and return the members it created."""

    root = Path(root)
    (root / MANIFEST).write_text(
        '[workspace]\nmembers = ["core", "app"]\n',
        encoding="utf-8",
    )
    members: list[Member] = []
    for name, body in (
        (
            "core",
            "fn double(x: i64) -> i64 {\n    return x * 2;\n}\n",
        ),
        (
            "app",
            'fn main() -> i64 {\n    println!("hello from app");\n    return 0;\n}\n',
        ),
    ):
        directory = root / name
        entry = directory / DEFAULT_ENTRY
        entry.parent.mkdir(parents=True, exist_ok=True)
        (directory / MANIFEST).write_text(
            f'[package]\nname = "{name}"\nentry = "{DEFAULT_ENTRY}"\n',
            encoding="utf-8",
        )
        entry.write_text(body, encoding="utf-8")
        members.append(Member(name, entry))
    return members
