"""std:path and std:time are opt-in modules carried by both parity lanes."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from tests._native_parity import parity_backends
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


def _expect(source: str, tmp_path: Path, expected: list[str]) -> None:
    for backend in parity_backends():
        completed = _run(source, tmp_path, backend)
        assert completed.returncode == 0, (backend, completed.stderr)
        lines = [line for line in completed.stdout.splitlines() if line.strip()]
        assert lines[: len(expected)] == expected, (backend, completed.stdout)


def _expect_failure(source: str, tmp_path: Path, backend: str) -> None:
    completed = _run(source, tmp_path, backend)
    assert completed.returncode != 0 or completed.stderr, (backend, completed.stdout)


def test_path_helpers_cover_posix_and_windows_spellings(tmp_path: Path) -> None:
    _expect(
        'include!("std:path");\n'
        "fn main() -> i64 {\n"
        'println!("{}", join_path(vec!["a".to_string(), "b".to_string(), "c".to_string()]));\n'
        'println!("{}", extension("a/b/c.txt".to_string()));\n'
        'println!("{}", stem("a/b/c.txt".to_string()));\n'
        'println!("{}", normalize("./a//b/../c".to_string()));\n'
        'println!("{}", normalize("C:\\\\Users\\\\a\\\\..\\\\b".to_string()));\n'
        'println!("{}", is_absolute("C:\\\\Users".to_string()));\n'
        'println!("{}", is_absolute("C:foo".to_string()));\n'
        'println!("{}", with_extension("notes.txt".to_string(), "md".to_string()));\n'
        'println!("{}", parent("a/b/c".to_string()).unwrap_or("none".to_string()));\n'
        "0\n}\n",
        tmp_path,
        [
            "a/b/c",
            "txt",
            "c",
            "a/c",
            "C:/Users/b",
            "true",
            "false",
            "notes.md",
            "a/b",
        ],
    )


def test_time_basic_clock_and_sleep(tmp_path: Path) -> None:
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
        tmp_path,
        ["true", "1h 2m 5s 0ms", "1"],
    )


def test_time_instant_monotonic(tmp_path: Path) -> None:
    _expect(
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let i1 = Instant::now().unwrap();\n"
        "sleep_blocking_ms(10).unwrap();\n"
        "let elapsed = i1.elapsed().unwrap();\n"
        'println!("{}", elapsed.as_millis() >= 5);\n'
        "0\n}\n",
        tmp_path,
        ["true"],
    )


def test_time_calendar_month_and_day_helpers(tmp_path: Path) -> None:
    _expect(
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let jan = DateTime::from_ymd_hms(2024, 1, 31, 12, 0, 0).unwrap();\n"
        "let feb = jan.add_months(1).unwrap();\n"
        'println!("{}-{}-{}", feb.year(), feb.month(), feb.day());\n'
        "let leap = DateTime::from_ymd_hms(2024, 2, 29, 0, 0, 0).unwrap();\n"
        "let back = leap.add_months(-12).unwrap();\n"
        'println!("{}-{}-{}", back.year(), back.month(), back.day());\n'
        "let d = DateTime::from_ymd_hms(2024, 3, 1, 23, 30, 0).unwrap();\n"
        "let next = d.add_days(1).unwrap();\n"
        'println!("{}-{}-{}", next.year(), next.month(), next.day());\n'
        "let start = d.start_of_day();\n"
        'println!("{}", start.hour() * 60 + start.minute());\n'
        "let off = DateTime::from_ymd_hms(2024, 1, 31, 1, 0, 0).unwrap().with_offset(120).unwrap();\n"
        "let shifted = off.add_months(1).unwrap();\n"
        'println!("{}", shifted.hour());\n'
        "println!(\"{}\", days_in_month(2024, 2));\n"
        "println!(\"{}\", days_in_month(2023, 2));\n"
        "println!(\"{}\", days_in_month(2024, 13));\n"
        "0\n}\n",
        tmp_path,
        ["2024-2-29", "2023-2-28", "2024-3-2", "0", "3", "29", "28", "0"],
    )


def test_time_duration_checked_arithmetic_ok(tmp_path: Path) -> None:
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
        tmp_path,
        ["5000", "0"],
    )


def test_time_duration_checked_add_overflow(tmp_path: Path) -> None:
    source = (
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let a = duration_ms(9223372036854775807);\n"
        "let b = duration_ms(1);\n"
        "let _ = a.checked_add(b).unwrap();\n"
        "0\n}\n"
    )
    for backend in parity_backends():
        _expect_failure(source, tmp_path, backend)


def test_time_duration_checked_mul_overflow(tmp_path: Path) -> None:
    source = (
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let a = duration_ms(9223372036854775807);\n"
        "let _ = a.checked_mul(2).unwrap();\n"
        "0\n}\n"
    )
    for backend in parity_backends():
        _expect_failure(source, tmp_path, backend)


def test_time_datetime_iso_roundtrip(tmp_path: Path) -> None:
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
        tmp_path,
        ["2026", "12", "26"],
    )


def test_time_datetime_checked_add_duration(tmp_path: Path) -> None:
    _expect(
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let dt = DateTime::from_ymd_hms(2026, 12, 26, 0, 0, 0).unwrap();\n"
        "let d = duration_secs(3600);\n"
        "let next = dt.checked_add_duration(d).unwrap();\n"
        'println!("{}", next.hour());\n'
        "0\n}\n",
        tmp_path,
        ["1"],
    )


def test_time_datetime_checked_add_duration_overflow(tmp_path: Path) -> None:
    source = (
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let dt = DateTime::from_timestamp_ms(9223372036854775807);\n"
        "let d = duration_ms(1);\n"
        "let _ = dt.checked_add_duration(d).unwrap();\n"
        "0\n}\n"
    )
    for backend in parity_backends():
        _expect_failure(source, tmp_path, backend)


def test_time_error_invalid_date(tmp_path: Path) -> None:
    source = (
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let _ = DateTime::from_ymd_hms(2026, 2, 30, 0, 0, 0).unwrap();\n"
        "0\n}\n"
    )
    for backend in parity_backends():
        _expect_failure(source, tmp_path, backend)


def test_time_error_invalid_offset(tmp_path: Path) -> None:
    source = (
        'include!("std:time");\n'
        "fn main() -> i64 {\n"
        "let dt = DateTime::from_ymd_hms(2026, 12, 26, 0, 0, 0).unwrap();\n"
        "let _ = dt.with_offset(900).unwrap();\n"
        "0\n}\n"
    )
    for backend in parity_backends():
        _expect_failure(source, tmp_path, backend)
