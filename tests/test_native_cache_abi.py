"""Native cache entries are bound to the interpreter that built them.

A PyO3 extension is linked against one interpreter's C API. Reusing an artefact
across interpreters does not degrade gracefully: importing a 3.14 build on 3.10
fails with ``undefined symbol: PyErr_SetRaisedException``, which surfaces as an
``INTERNALERROR`` during collection rather than as a rebuild. These tests pin
the two things that make the cache behave: the interpreter is part of the key,
and a manifest recorded for another interpreter is not treated as a hit.

No cargo build runs here — the checks are filesystem-only on purpose, so they
stay in the fast lane and can be reasoned about on any host.
"""

from __future__ import annotations

import json
import sys
import sysconfig

import pytest

from backends.rust.compiler import NativeBackend, _interpreter_tag


def _write_manifest(build_dir, module="polyglot_native", interpreter=None, ext="x.so"):
    build_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "source_hash": build_dir.name,
        "module": module,
        "extension": ext,
    }
    if interpreter is not None:
        manifest["interpreter"] = interpreter
    (build_dir / ".polyglot-manifest.json").write_text(json.dumps(manifest))
    (build_dir / ext).write_bytes(b"\x7fELF placeholder")
    return build_dir


def test_interpreter_tag_names_the_minor_and_platform():
    tag = _interpreter_tag()
    assert tag.startswith(f"cp{sys.version_info[0]}{sys.version_info[1]}-")
    assert tag.endswith(sysconfig.get_platform())


def test_a_manifest_from_another_interpreter_is_not_a_hit(tmp_path):
    backend = NativeBackend(cache_dir=tmp_path)
    build_dir = _write_manifest(
        tmp_path / "deadbeefdeadbeef", interpreter="cp312-other"
    )
    assert backend._is_built(build_dir, "polyglot_native") is False


def test_a_manifest_without_an_interpreter_is_not_a_hit(tmp_path):
    # Entries written before the tag existed cannot be distinguished from a
    # foreign build, so they are rebuilt once instead of trusted.
    backend = NativeBackend(cache_dir=tmp_path)
    build_dir = _write_manifest(tmp_path / "cafecafecafecafe")
    assert backend._is_built(build_dir, "polyglot_native") is False


def test_a_matching_manifest_and_extension_is_a_hit(tmp_path):
    backend = NativeBackend(cache_dir=tmp_path)
    build_dir = _write_manifest(
        tmp_path / "0123456789abcdef", interpreter=_interpreter_tag()
    )
    assert backend._is_built(build_dir, "polyglot_native") is True


@pytest.mark.parametrize("module", ["other_module"])
def test_a_manifest_for_another_module_is_not_a_hit(tmp_path, module):
    backend = NativeBackend(cache_dir=tmp_path)
    build_dir = _write_manifest(
        tmp_path / "fedcba9876543210",
        module=module,
        interpreter=_interpreter_tag(),
    )
    assert backend._is_built(build_dir, "polyglot_native") is False
