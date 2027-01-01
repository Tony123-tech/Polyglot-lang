"""Focused tests for tools/auto_audit_fix.py."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("auto_audit_fix", ROOT / "tools" / "auto_audit_fix.py")
mod = importlib.util.module_from_spec(spec)
sys.modules["auto_audit_fix"] = mod
spec.loader.exec_module(mod)


def test_ab079_flags_missing_docstring(tmp_path):
    p = tmp_path / "test_x.py"
    p.write_text("import os\n", encoding="utf-8")
    assert mod.rule_ab079(p)


def test_ab079_clean_with_docstring(tmp_path):
    p = tmp_path / "test_x.py"
    p.write_text('"""doc."""\nimport os\n', encoding="utf-8")
    assert not mod.rule_ab079(p)


def test_redundant_clone_detected(tmp_path):
    p = tmp_path / "x.poly"
    p.write_text("let mut out = values.clone();\n", encoding="utf-8")
    assert mod.rule_poly_redundant_clone(p)


def test_redundant_clone_clean(tmp_path):
    p = tmp_path / "x.poly"
    p.write_text("let mut out = values;\n", encoding="utf-8")
    assert not mod.rule_poly_redundant_clone(p)


def test_span_roundtrip():
    src = "abc\ndef\nghi"
    # node spanning line2 col0 to line2 col3
    class N:
        lineno = 2; col_offset = 0; end_lineno = 2; end_col_offset = 3
    s, e = mod.span_slice(src, N())
    assert src.encode()[s:e] == b"def"
    assert mod.apply_span_edit(src, s, e, "XYZ") == "abc\nXYZ\nghi"


def test_fingerprint_dedup():
    a = mod.Finding("R", "p", 1, 0, 1, 0, "m")
    b = mod.Finding("R", "p", 1, 0, 1, 0, "m")
    assert a.fingerprint == b.fingerprint


def test_ddmin():
    items = [1, 2, 3, 4]
    # interesting if contains 3
    def t(xs):
        return 3 in xs
    res = mod.ddmin(items, t)
    assert res == [3]


def test_known_rule_names_has_core_rules():
    names = set(mod._known_rule_names())
    assert "AB-079" in names
    assert "CLONE-DETECT" in names
    assert "DOCSTRING-SYNC" in names


def test_clone_detection_ignores_trivial_and_needs_three(tmp_path):
    p = tmp_path / "x.py"
    line = "value = compute_something_long(alpha, beta)"
    p.write_text(f"import os\n{line}\n{line}\n", encoding="utf-8")
    assert not mod.clone_detection(p)
    p.write_text(f"{line}\n{line}\n{line}\n", encoding="utf-8")
    assert len(mod.clone_detection(p)) == 1


def test_docstring_sync_skips_tests_and_private(tmp_path):
    src = "def _private():\n    pass\n\ndef public():\n    pass\n"
    p = tmp_path / "module_x.py"
    p.write_text(src, encoding="utf-8")
    findings = mod.docstring_signature_sync(p)
    assert [f.message for f in findings] == ["missing docstring for public"]
    tp = tmp_path / "test_module.py"
    tp.write_text(src, encoding="utf-8")
    assert not mod.docstring_signature_sync(tp)


def test_duplicate_branch_flags_only_equal_bodies(tmp_path):
    same = tmp_path / "same.py"
    same.write_text("if flag:\n    work()\nelse:\n    work()\n", encoding="utf-8")
    assert len(mod.duplicate_branch_merger(same)) == 1
    other = tmp_path / "other.py"
    other.write_text("if flag:\n    work()\nelse:\n    stop()\n", encoding="utf-8")
    assert not mod.duplicate_branch_merger(other)


def test_div_zero_ignores_strings_and_comments(tmp_path):
    p = tmp_path / "x.py"
    p.write_text('url = "http://a/b"\n# a / b in prose\n', encoding="utf-8")
    assert not mod.rule_div_zero_path(p)
    p.write_text("ratio = total / count\n", encoding="utf-8")
    assert len(mod.rule_div_zero_path(p)) == 1


def test_panic_rule_ignores_string_literals(tmp_path):
    p = tmp_path / "x.py"
    p.write_text('help_text = "use panic! or unwrap() carefully"\n', encoding="utf-8")
    assert not mod.panic_to_result_migrator(p)
    p.write_text("value = maybe.unwrap()\n", encoding="utf-8")
    assert len(mod.panic_to_result_migrator(p)) == 1


def test_unused_mut_param_skips_self_and_strings(tmp_path):
    p = tmp_path / "x.py"
    p.write_text('src = "fn f(&mut self, mut x: i64)"\n', encoding="utf-8")
    assert not mod.unused_mut_param_demotion(p)
    p.write_text("fn f(mut x: i64) {}\n", encoding="utf-8")
    assert len(mod.unused_mut_param_demotion(p)) == 1


def test_magic_number_ignores_strings(tmp_path):
    p = tmp_path / "x.py"
    p.write_text('line = "page = 4096"\n', encoding="utf-8")
    assert not mod.magic_number_extractor(p)
    p.write_text("page = 4096\n", encoding="utf-8")
    assert len(mod.magic_number_extractor(p)) == 1


def test_comprehension_only_flags_poly(tmp_path):
    py = tmp_path / "x.py"
    py.write_text("values = [x for x in items]\n", encoding="utf-8")
    assert not mod.rule_comprehension_lowering(py)
    poly = tmp_path / "x.poly"
    poly.write_text("let ys = [x for x in items];\n", encoding="utf-8")
    assert len(mod.rule_comprehension_lowering(poly)) == 1
