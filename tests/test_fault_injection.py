"""Tests for the fatal allocator schedule and I/O fault-injection harness."""

from __future__ import annotations

import pytest

from backends.python.translator import compile_rust
from compiler.core.include_expander import load_program
from tools.abi_parity.spec import IO_ERROR_CODES, IO_KIND_TO_CODE
from tools.fault_injection.allocator import (
    FaultAllocator,
    FaultSchedule,
    InjectedOOM,
    make_stress_schedules,
    smoke_fail_points,
)
from tools.fault_injection.io_seam import (
    HostSeam,
    IoError,
    install_into_namespace,
)
from tools.fault_injection.stdlib_faults import run_fault_suite

# ---------------------------------------------------------------------------
# Fault schedules and allocator.
# ---------------------------------------------------------------------------


def test_schedule_rejects_non_positive_fail_after_and_negative_budget():
    with pytest.raises(ValueError, match="fail_after"):
        FaultSchedule(fail_after=0)
    with pytest.raises(ValueError, match="budget"):
        FaultSchedule(budget=-1)
    with pytest.raises(TypeError, match="fail_after"):
        FaultSchedule(fail_after=True)


def test_fail_after_n_fails_exactly_the_nth_allocation():
    allocator = FaultAllocator(fail_after=3)
    assert allocator.alloc(1, "one") == 1
    assert allocator.alloc(2, "two") == 2
    with pytest.raises(InjectedOOM) as error:
        allocator.alloc(1, "three")
    assert error.value.attempt == 3
    assert allocator.attempts == 3
    # A failed allocation did not charge the budget.
    assert allocator.used == 3


def test_fail_after_beyond_the_run_never_raises():
    allocator = FaultAllocator(fail_after=99)
    for _ in range(5):
        allocator.alloc(1)
    assert allocator.attempts == 5 and allocator.used == 5


def test_budget_cap_stops_the_allocation_that_would_exceed_it():
    allocator = FaultAllocator(budget=4)
    allocator.alloc(2)
    allocator.alloc(2)
    with pytest.raises(InjectedOOM, match="budget 4"):
        allocator.alloc(1)
    assert allocator.used == 4
    assert allocator.peak == 4


def test_schedule_and_direct_options_are_mutually_exclusive():
    with pytest.raises(ValueError, match="either schedule"):
        FaultAllocator(FaultSchedule(fail_after=1), fail_after=1)


def test_stress_schedules_are_deterministic_and_cover_every_nth():
    first = make_stress_schedules(3)
    second = make_stress_schedules(3)
    assert first == second
    assert [item.fail_after for item in first if item.fail_after is not None] == [
        1,
        2,
        3,
    ]
    assert [item.budget for item in first if item.budget is not None] == [0, 1, 2, 3]


def test_smoke_fail_points_are_small_and_deterministic():
    assert smoke_fail_points(0) == ()
    assert smoke_fail_points(1) == (1,)
    assert smoke_fail_points(10) == (1, 5, 10)
    assert smoke_fail_points(10) == smoke_fail_points(10)


# ---------------------------------------------------------------------------
# I/O seam, partial writes and buffered models.
# ---------------------------------------------------------------------------


def test_io_kind_map_covers_e001_to_e008_and_required_kinds():
    assert set(IO_ERROR_CODES) == {f"E{index:03d}" for index in range(1, 9)}
    for kind in ("OutOfMemory", "Interrupted", "UnexpectedEof", "WouldBlock"):
        assert IO_KIND_TO_CODE[kind] in IO_ERROR_CODES
    with pytest.raises(ValueError, match="unknown IoError kind"):
        IoError.from_kind("Meteor", "boom")


def test_host_seam_missing_file_is_e001_and_partial_write_is_e007():
    seam = HostSeam()
    with pytest.raises(IoError) as missing:
        seam.read_text("nope")
    assert missing.value.code == "E001"
    assert missing.value.kind == "NotFound"

    seam.queue_fault("write", "WouldBlock", after_bytes=3)
    with pytest.raises(IoError) as partial:
        seam.write_text("dst", "abcdef")
    assert partial.value.code == "E007"
    assert partial.value.kind == "WouldBlock"
    assert seam.files["dst"] == "abc"
    assert seam.write_sizes == [3]


def _io_namespace(tmp_path) -> dict:
    main = tmp_path / "io_probe.poly"
    main.write_text('include!("std:io");\nfn main() -> i64 { 0 }\n', encoding="utf-8")
    return compile_rust(load_program(main))


def test_real_io_declarations_exist_and_typed_cursor_reads(tmp_path):
    ns = _io_namespace(tmp_path)
    for name in ("Cursor", "BufReader", "BufWriter"):
        assert callable(ns[name]), name
    cursor = ns["Cursor"].new(list(b"abcdef"))
    assert cursor.read(2) == list(b"ab")
    assert cursor.pos() == 2 and cursor.remaining() == 4
    assert cursor.read_u8().unwrap() == ord("c")


def test_copy_with_buffer_size_is_identical_at_every_chunk_size(tmp_path):
    ns = _io_namespace(tmp_path)
    payload = "0123456789"
    for size in (1, 2, 3, 5, 16):
        seam = HostSeam(files={"src": payload})
        install_into_namespace(ns, seam)
        got = ns["copy"]("src", "dst", size)
        assert got.is_ok() and got.unwrap() == len(payload), size
        assert seam.files["dst"] == payload, size


def test_bufwriter_partial_write_persists_only_the_accepted_prefix(tmp_path):
    ns = _io_namespace(tmp_path)
    data = b"abcdefghij"
    for size in (1, 2, 3, 5, 16):
        seam = HostSeam()
        install_into_namespace(ns, seam)
        seam.queue_fault("write", "WouldBlock", after_bytes=5)
        writer = ns["BufWriter"].new("dst", size).unwrap()
        result = writer.write(list(data))
        if result.is_ok():
            result = writer.close()
        assert result.is_err()
        assert IO_KIND_TO_CODE["WouldBlock"] in result.unwrap_err()
        assert seam.raw_files["dst"] == data[:5]


def test_bufreader_propagates_injected_error_code(tmp_path):
    ns = _io_namespace(tmp_path)
    data = b"abcdefghij"
    for size in (1, 2, 4, 8):
        seam = HostSeam(files={"blob": data.decode("ascii")})
        install_into_namespace(ns, seam)
        seam.queue_fault("read", "UnexpectedEof", skip=1)
        reader = ns["BufReader"].new("blob", size).unwrap()
        result = reader.read(-1)
        assert result.is_err()
        assert "E004" in result.unwrap_err()


def test_io_buf_size_must_be_positive_and_copy_refuses_it(tmp_path):
    ns = _io_namespace(tmp_path)
    for size in (0, -1, -10):
        for type_name in ("BufReader", "BufWriter"):
            result = ns[type_name].new("blob", size)
            assert result.is_err(), (type_name, size)
            assert "E003 InvalidInput: buf_size must be >= 1" in result.unwrap_err()
        seam = HostSeam(files={"src": "abc"})
        install_into_namespace(ns, seam)
        copied = ns["copy"]("src", "dst", size)
        assert copied.is_err(), size
        assert "E003 InvalidInput: buf_size must be >= 1" in copied.unwrap_err()
        assert "dst" not in seam.files


def test_io_read_size_zero_reads_nothing_and_negative_reads_rest(tmp_path):
    ns = _io_namespace(tmp_path)
    seam = HostSeam(files={"blob": "abcdef"})
    install_into_namespace(ns, seam)
    reader = ns["BufReader"].new("blob", 2).unwrap()
    assert reader.read(0).unwrap() == []
    assert reader.position() == 0 and reader.fill_count() == 0
    assert reader.read(-1).unwrap() == list(b"abcdef")
    assert reader.position() == 6
    assert reader.read(1).unwrap() == []
    end = reader.read_u8()
    assert end.is_err() and "E004 UnexpectedEof" in end.unwrap_err()

    cursor = ns["Cursor"].new(list(b"xyz"))
    assert cursor.read(0) == []
    assert cursor.pos() == 0
    assert cursor.read(-1) == list(b"xyz")
    assert cursor.remaining() == 0


def test_io_module_exports_no_placeholder_stubs(tmp_path):
    ns = _io_namespace(tmp_path)
    assert "empty_read" not in ns
    assert "sink_write" not in ns


def test_host_seam_tcp_exchange_is_installed_and_can_fail(tmp_path):
    program = tmp_path / "http_probe.poly"
    program.write_text(
        'include!("std:http_socket");\nfn main() -> i64 { 0 }\n', encoding="utf-8"
    )
    ns = compile_rust(load_program(program))
    seam = HostSeam()
    seam.tcp_reply = (
        "HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nhi"
    )
    install_into_namespace(ns, seam)

    reply = ns["fetch"]("http://example.com/x?y=1")
    assert reply.is_ok()
    response = reply.unwrap()
    assert (response.status, response.body) == (200, "hi")
    host, port, request, timeout_ms = seam.tcp_calls[0]
    assert (host, port, timeout_ms) == ("example.com", 80, 30000)
    assert "GET /x?y=1 HTTP/1.1\r\n" in request
    assert "Connection: close\r\n" in request

    seam.queue_fault("tcp", "Timeout")
    timed_out = ns["fetch"]("http://example.com/x")
    assert timed_out.is_err()
    assert timed_out.unwrap_err() == ns["HttpError"].Timeout

    seam.queue_fault("tcp", "WouldBlock")
    failed = ns["fetch"]("http://example.com/x")
    assert failed.is_err()
    assert failed.unwrap_err() == ns["HttpError"].Transport(
        "E007: WouldBlock: tcp example.com:80"
    )


# ---------------------------------------------------------------------------
# Stdlib fault suite.
# ---------------------------------------------------------------------------


def test_stdlib_fault_suite_smoke_is_clean():
    report = run_fault_suite(smoke=True)
    assert report["ok"], report["findings"]
    names = {check["name"] for check in report["checks"]}
    assert names == {"std:collections", "std:algo", "std:yaml", "std:io"}
    assert report["schedules"] > 0
    assert all(check["schedules"] > 0 for check in report["checks"])
