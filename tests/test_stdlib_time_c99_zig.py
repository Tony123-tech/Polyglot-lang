"""Focused std:time tests for the C99 and Zig backends."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from tests.test_interpolation import ROOT


def _run(source: str, tmp_path: Path, backend: str) -> subprocess.CompletedProcess[str]:
    path = tmp_path / "main.poly"
    path.write_text(source, encoding="utf-8")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    env.pop("POLYGLOT_CLI_SUBPROCESS", None)
    return subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(path), "--backend", backend],
        check=False,
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
    )


def _expect(source: str, backend: str, tmp_path: Path, expected: list[str]) -> None:
    completed = _run(source, tmp_path, backend)
    assert completed.returncode == 0, (backend, completed.stderr)
    lines = [line for line in completed.stdout.splitlines() if line.strip()]
    assert lines[: len(expected)] == expected, (backend, completed.stdout)


def _expect_failure(source: str, backend: str, tmp_path: Path) -> None:
    completed = _run(source, tmp_path, backend)
    assert completed.returncode != 0 or completed.stderr, (backend, completed.stdout)


# ---------------------------------------------------------------------------
# Zig
# ---------------------------------------------------------------------------


def test_zig_time_basic_clock_and_sleep(tmp_path: Path) -> None:
    if shutil.which("zig") is None:
        import pytest

        pytest.skip("zig not on PATH")
    _expect(
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let start = now_ms().unwrap();\n"
        "sleep_blocking_ms(5).unwrap();\n"
        "let gap = elapsed_ms(start).unwrap();\n"
        'println!("{}", gap >= 4);\n'
        "let d = duration_secs(3725);\n"
        'println!("{}", format_duration(d));\n'
        'println!("{}", duration_ms(1500).as_secs());\n'
        "0\n}\n",
        "zig",
        tmp_path,
        ["true", "1h 2m 5s 0ms", "1"],
    )


def test_zig_time_checked_arithmetic(tmp_path: Path) -> None:
    if shutil.which("zig") is None:
        import pytest

        pytest.skip("zig not on PATH")
    _expect(
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let a = duration_ms(2000);\n"
        "let b = duration_ms(3000);\n"
        "let sum = a.checked_add(b).unwrap();\n"
        'println!("{}", sum.as_millis());\n'
        "let zero = a.checked_mul(0).unwrap();\n"
        'println!("{}", zero.as_millis());\n'
        "0\n}\n",
        "zig",
        tmp_path,
        ["5000", "0"],
    )


def test_zig_time_overflow_failures(tmp_path: Path) -> None:
    if shutil.which("zig") is None:
        import pytest

        pytest.skip("zig not on PATH")
    source = (
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let a = duration_ms(9223372036854775807);\n"
        "let b = duration_ms(1);\n"
        "let _ = a.checked_add(b).unwrap();\n"
        "0\n}\n"
    )
    _expect_failure(source, "zig", tmp_path)


def test_zig_time_from_ymd_hms(tmp_path: Path) -> None:
    if shutil.which("zig") is None:
        import pytest

        pytest.skip("zig not on PATH")
    _expect(
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let dt = DateTime::from_ymd_hms(2026, 12, 26, 14, 6, 42).unwrap();\n"
        'println!("{}", dt.year());\n'
        'println!("{}", dt.month());\n'
        'println!("{}", dt.day());\n'
        'println!("{}", dt.hour());\n'
        'println!("{}", dt.minute());\n'
        'println!("{}", dt.second());\n'
        "0\n}\n",
        "zig",
        tmp_path,
        ["2026", "12", "26", "14", "6", "42"],
    )


def test_zig_time_iso_roundtrip(tmp_path: Path) -> None:
    if shutil.which("zig") is None:
        import pytest

        pytest.skip("zig not on PATH")
    _expect(
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let dt = DateTime::from_ymd_hms(2026, 12, 26, 14, 6, 42).unwrap();\n"
        "let s = dt.to_iso_string();\n"
        "let parsed = DateTime::parse_iso(s).unwrap();\n"
        'println!("{}", parsed.year());\n'
        'println!("{}", parsed.month());\n'
        'println!("{}", parsed.day());\n'
        "0\n}\n",
        "zig",
        tmp_path,
        ["2026", "12", "26"],
    )


def test_zig_time_checked_add_duration(tmp_path: Path) -> None:
    if shutil.which("zig") is None:
        import pytest

        pytest.skip("zig not on PATH")
    _expect(
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let dt = DateTime::from_ymd_hms(2026, 12, 26, 0, 0, 0).unwrap();\n"
        "let d = duration_secs(3600);\n"
        "let next = dt.checked_add_duration(d).unwrap();\n"
        'println!("{}", next.hour());\n'
        "0\n}\n",
        "zig",
        tmp_path,
        ["1"],
    )


def test_zig_time_invalid_date(tmp_path: Path) -> None:
    if shutil.which("zig") is None:
        import pytest

        pytest.skip("zig not on PATH")
    source = (
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let _ = DateTime::from_ymd_hms(2026, 2, 30, 0, 0, 0).unwrap();\n"
        "0\n}\n"
    )
    _expect_failure(source, "zig", tmp_path)


# ---------------------------------------------------------------------------
# C99
# ---------------------------------------------------------------------------


def test_c99_time_duration_checked_arithmetic(tmp_path: Path) -> None:
    if shutil.which("cc") is None and shutil.which("gcc") is None:
        import pytest

        pytest.skip("no C compiler")
    source = (
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let a = duration_ms(2000);\n"
        "let b = duration_ms(3000);\n"
        "let r = a.checked_add(b);\n"
        "match r {\n"
        "    Ok(sum) => if sum.as_millis() == 5000 { 0 } else { 1 },\n"
        "    Err(_) => 2,\n"
        "}\n"
        "}\n"
    )
    completed = _run(source, tmp_path, "c99")
    assert completed.returncode == 0, (completed.stdout, completed.stderr)


def test_c99_time_overflow_failures(tmp_path: Path) -> None:
    if shutil.which("cc") is None and shutil.which("gcc") is None:
        import pytest

        pytest.skip("no C compiler")
    source = (
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let a = duration_ms(9223372036854775807);\n"
        "let b = duration_ms(1);\n"
        "let r = a.checked_add(b);\n"
        "match r {\n"
        "    Ok(_) => 1,\n"
        "    Err(_) => 0,\n"
        "}\n"
        "}\n"
    )
    completed = _run(source, tmp_path, "c99")
    assert completed.returncode == 0, (completed.stdout, completed.stderr)


def test_c99_time_from_ymd_hms(tmp_path: Path) -> None:
    if shutil.which("cc") is None and shutil.which("gcc") is None:
        import pytest

        pytest.skip("no C compiler")
    source = (
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let r = DateTime::from_ymd_hms(2026, 12, 26, 14, 6, 42);\n"
        "match r {\n"
        "    Ok(dt) => if dt.timestamp_ms == 1798294002000 { 0 } else { 1 },\n"
        "    Err(_) => 2,\n"
        "}\n"
        "}\n"
    )
    completed = _run(source, tmp_path, "c99")
    assert completed.returncode == 0, (completed.stdout, completed.stderr)


def test_c99_time_invalid_date(tmp_path: Path) -> None:
    if shutil.which("cc") is None and shutil.which("gcc") is None:
        import pytest

        pytest.skip("no C compiler")
    source = (
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let r = DateTime::from_ymd_hms(2026, 2, 30, 0, 0, 0);\n"
        "match r {\n"
        "    Ok(_) => 1,\n"
        "    Err(_) => 0,\n"
        "}\n"
        "}\n"
    )
    completed = _run(source, tmp_path, "c99")
    assert completed.returncode == 0, (completed.stdout, completed.stderr)


# ---------------------------------------------------------------------------
# C99 unsupported diagnostics
# ---------------------------------------------------------------------------


def _c99_diagnostic(source: str, tmp_path: Path) -> str:
    completed = _run(source, tmp_path, "c99")
    assert completed.returncode != 0, (completed.stdout, completed.stderr)
    return completed.stderr


def test_c99_diag_elapsed(tmp_path: Path) -> None:
    if shutil.which("cc") is None and shutil.which("gcc") is None:
        import pytest

        pytest.skip("no C compiler")
    src = (
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let i = Instant::now().unwrap();\n"
        "let _ = i.elapsed();\n"
        "0\n}\n"
    )
    err = _c99_diagnostic(src, tmp_path)
    assert "unsupported" in err.lower() or "C99Unsupported" in err


def test_c99_civil_year(tmp_path: Path) -> None:
    if shutil.which("cc") is None and shutil.which("gcc") is None:
        import pytest

        pytest.skip("no C compiler")
    src = (
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let r = DateTime::from_ymd_hms(2026, 12, 26, 14, 6, 42);\n"
        "match r {\n"
        "    Ok(dt) => dt.year(),\n"
        "    Err(_) => -1,\n"
        "}\n"
        "}\n"
    )
    completed = _run(src, tmp_path, "c99")
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "2026"




# ---------------------------------------------------------------------------
# Zig edge cases
# ---------------------------------------------------------------------------


def test_zig_time_leap_year_and_invalid_date(tmp_path: Path) -> None:
    if shutil.which("zig") is None:
        import pytest

        pytest.skip("zig not on PATH")
    _expect(
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let dt = DateTime::from_ymd_hms(2024, 2, 29, 0, 0, 0).unwrap();\n"
        'println!("{}", dt.month());\n'
        'println!("{}", dt.day());\n'
        "let r = DateTime::from_ymd_hms(2023, 2, 29, 0, 0, 0);\n"
        "match r {\n"
        "    Ok(_) => println!(\"bad\"),\n"
        "    Err(_) => println!(\"ok\"),\n"
        "}\n"
        "0\n}\n",
        "zig",
        tmp_path,
        ["2", "29", "ok"],
    )


def test_zig_time_tz_offset_roundtrip(tmp_path: Path) -> None:
    if shutil.which("zig") is None:
        import pytest

        pytest.skip("zig not on PATH")
    _expect(
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let dt = DateTime::from_ymd_hms(2026, 12, 26, 14, 6, 42).unwrap();\n"
        "let off = dt.with_offset(120).unwrap();\n"
        "let s = off.to_iso_string();\n"
        'println!("{}", s);\n'
        "0\n}\n",
        "zig",
        tmp_path,
        ["2026-12-26T16:06:42.000+02:00"],
    )


def test_zig_time_checked_add_duration_overflow(tmp_path: Path) -> None:
    if shutil.which("zig") is None:
        import pytest

        pytest.skip("zig not on PATH")
    source = (
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let dt = DateTime::from_timestamp_ms(9223372036854775807);\n"
        "let d = duration_ms(1);\n"
        "let _ = dt.checked_add_duration(d).unwrap();\n"
        "0\n}\n"
    )
    _expect_failure(source, "zig", tmp_path)


