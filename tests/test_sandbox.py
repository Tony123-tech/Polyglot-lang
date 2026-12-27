"""The sandbox surface: declarative memory plans and the refusal of real host calls."""

from __future__ import annotations

import builtins

import pytest

from runtime.diagnostics import PillarError
from security.sandbox import (
    DEFAULT_TAINT_BUDGET,
    DYNAMIC_CODE_SINKS,
    POLICY_SINKS,
    REFERENCE_CAVEAT,
    TAINT_RISKS,
    TAINT_SOURCE_KINDS,
    ZEROIZATION_CAVEAT,
    CapabilityEpoch,
    CfiTargetSpec,
    HeapRegionSpec,
    PkuDomainSpec,
    SandboxPlan,
    SourceLocation,
    SpectreBarrierPlan,
    SpectreSite,
    SyscallRule,
    TaggedCapability,
    TaintedValue,
    TaintReport,
    sandbox_cfi_shadow_stack_emit,
    sandbox_deterministic_fuel_meter,
    sandbox_ebpf_syscall_synthesize,
    sandbox_fat_pointer_bounds_verify,
    sandbox_mprotect_heap_isolate,
    sandbox_pku_mpk_domain_switch,
    sandbox_spectre_lfence_inject,
    sandbox_taint_flow_enforce,
    sandbox_violation_trap_recover,
    sandbox_zeroize_secret_drop,
)


def _assert_error(
    excinfo: pytest.ExceptionInfo[PillarError],
    code: str,
    span: tuple[int, int] | None = None,
    line: int | None = None,
    col: int | None = None,
) -> PillarError:
    error = excinfo.value
    assert isinstance(error, PillarError)
    assert error.code == code
    if span is not None:
        assert error.span == span
    if line is not None:
        assert error.line == line
    if col is not None:
        assert error.col == col
    return error


# 71. mprotect heap isolation ------------------------------------------------


def test_mprotect_plan_is_declarative_and_deterministic() -> None:
    plan = sandbox_mprotect_heap_isolate(
        (HeapRegionSpec("heap", 5000, "rw"), ("meta", 100, "ro")),
        page_size=4096,
        guard_pages=1,
    )
    assert REFERENCE_CAVEAT in plan.caveat
    assert plan.page_size == 4096
    assert plan.total_layout == 24576
    assert [(region.name, region.base, region.size) for region in plan.regions] == [
        ("heap", 4096, 8192),
        ("meta", 16384, 4096),
    ]
    assert plan.regions[0].guard_before == (0, 4096)
    assert plan.regions[0].guard_after == (12288, 16384)
    assert plan.regions[1].guard_after == (20480, 24576)


def test_mprotect_rejects_real_mprotect_with_span() -> None:
    with pytest.raises(PillarError) as excinfo:
        sandbox_mprotect_heap_isolate(
            [("heap", 4096)], span=(11, 22), line=7, col=9, execute=True
        )
    error = _assert_error(excinfo, "E007", (11, 22), 7, 9)
    assert "mprotect" in str(error)


def test_mprotect_plan_execution_boundary_uses_recorded_span() -> None:
    plan = sandbox_mprotect_heap_isolate([("heap", 4096)], span=(3, 8), line=2, col=1)
    with pytest.raises(PillarError) as excinfo:
        plan.apply()
    _assert_error(excinfo, "E007", (3, 8), 2, 1)


@pytest.mark.parametrize(
    ("regions", "code"),
    [
        ([("heap", 0)], "E001"),
        ([("heap", -1)], "E001"),
        ([("heap", 10, "rwx")], "E003"),
        ([("heap", 10), ("heap", 10)], "E003"),
    ],
)
def test_mprotect_validates_policy(regions: object, code: str) -> None:
    with pytest.raises(PillarError) as excinfo:
        sandbox_mprotect_heap_isolate(regions)
    _assert_error(excinfo, code)


def test_prebuilt_spec_dataclasses_are_validated() -> None:
    with pytest.raises(PillarError) as excinfo:
        sandbox_mprotect_heap_isolate(
            [HeapRegionSpec("bad name", 10)],
            span=(3, 8),
            line=2,
            col=1,
        )
    _assert_error(excinfo, "E003", (3, 8), 2, 1)

    with pytest.raises(PillarError) as excinfo:
        sandbox_ebpf_syscall_synthesize(
            [SyscallRule("bad name", action="deny")],
            span=(4, 9),
            line=3,
            col=2,
        )
    _assert_error(excinfo, "E003", (4, 9), 3, 2)

    with pytest.raises(PillarError) as excinfo:
        sandbox_pku_mpk_domain_switch(
            [PkuDomainSpec("public", 42, "rw")],
            span=(5, 10),
            line=4,
            col=3,
        )
    _assert_error(excinfo, "E001", (5, 10), 4, 3)

    with pytest.raises(PillarError) as excinfo:
        sandbox_cfi_shadow_stack_emit(
            [CfiTargetSpec("main", -1)],
            span=(6, 11),
            line=5,
            col=4,
        )
    _assert_error(excinfo, "E003", (6, 11), 5, 4)


# 72. Declarative syscall allowlist ------------------------------------------


def test_ebpf_emits_portable_allowlist_with_deny_precedence() -> None:
    plan = sandbox_ebpf_syscall_synthesize(
        ["read", SyscallRule("write", number=1)],
        deny=[("read", "deny")],
    )
    assert plan.default_action == "deny"
    assert plan.emit() == (
        SyscallRule("read", action="deny", number=None, constraints=()),
        SyscallRule("write", action="allow", number=1, constraints=()),
    )
    assert (
        plan.digest
        == sandbox_ebpf_syscall_synthesize([("write", 1), "read"], deny=["read"]).digest
    )
    assert REFERENCE_CAVEAT in plan.caveat


def test_ebpf_real_backends_are_rejected_with_span() -> None:
    plan = sandbox_ebpf_syscall_synthesize(["read"], span=(20, 31), line=4, col=5)
    with pytest.raises(PillarError) as excinfo:
        plan.to_bpf()
    _assert_error(excinfo, "E007", (20, 31), 4, 5)
    with pytest.raises(PillarError) as excinfo:
        plan.to_seatbelt()
    _assert_error(excinfo, "E007", (20, 31), 4, 5)
    with pytest.raises(PillarError) as excinfo:
        sandbox_ebpf_syscall_synthesize(["read"], span=(1, 2), execute=True)
    _assert_error(excinfo, "E007", (1, 2))


def test_ebpf_validates_rules_and_constraints() -> None:
    with pytest.raises(PillarError) as excinfo:
        sandbox_ebpf_syscall_synthesize(["read", ("read", "allow", 7)])
    _assert_error(excinfo, "E002")
    with pytest.raises(PillarError) as excinfo:
        sandbox_ebpf_syscall_synthesize([("read", "allow", None, ("bad",))])
    _assert_error(excinfo, "E003")
    assert sandbox_ebpf_syscall_synthesize(
        [], deny=[{"name": "read", "constraints": ["fd>=0", "count<=4096"]}]
    ).emit() == (
        SyscallRule(
            "read",
            action="deny",
            constraints=("fd>=0", "count<=4096"),
        ),
    )


# 73. PKU / MPK domain switching --------------------------------------------


def test_pku_simulates_domain_tokens_and_transitions() -> None:
    plan = sandbox_pku_mpk_domain_switch(
        [
            PkuDomainSpec("public", 1, "rw"),
            PkuDomainSpec("secret", 2, "ro"),
        ],
        switches=[("public", "secret"), ("secret", "public")],
    )
    assert [token.render() for token in plan.tokens] == [
        "public:pkey=1:rw",
        "secret:pkey=2:ro",
    ]
    assert plan.current == "public"
    assert [transition.target for transition in plan.transitions] == [
        "secret",
        "public",
    ]
    assert plan.transitions[0].token.pkey == 2
    assert REFERENCE_CAVEAT in plan.caveat


def test_pku_rejects_real_mpk_with_span() -> None:
    with pytest.raises(PillarError) as excinfo:
        sandbox_pku_mpk_domain_switch(
            [("public", 0)], span=(40, 50), line=8, col=11, execute=True
        )
    error = _assert_error(excinfo, "E007", (40, 50), 8, 11)
    assert "MPK/POE" in str(error)


def test_pku_validates_keys_policy_and_transition_continuity() -> None:
    with pytest.raises(PillarError) as excinfo:
        sandbox_pku_mpk_domain_switch([("public", 16)])
    _assert_error(excinfo, "E001")
    with pytest.raises(PillarError) as excinfo:
        sandbox_pku_mpk_domain_switch(
            [("a", 0), ("b", 1)],
            switches=[("b", "a")],
            allowed_edges=[("a", "b")],
        )
    _assert_error(excinfo, "E002")
    with pytest.raises(PillarError) as excinfo:
        sandbox_pku_mpk_domain_switch([("a", 0)], current="missing")
    _assert_error(excinfo, "E003")


def test_pku_plan_activate_is_e007_with_recorded_span() -> None:
    plan = sandbox_pku_mpk_domain_switch([("a", 0)], span=(2, 4), line=3, col=6)
    with pytest.raises(PillarError) as excinfo:
        plan.activate()
    _assert_error(excinfo, "E007", (2, 4), 3, 6)


# 74. Fat-pointer bounds verification ---------------------------------------


def test_fat_pointer_accepts_valid_spatial_and_temporal_access() -> None:
    capability = TaggedCapability("buffer", 100, 16, offset=4, alignment=4)
    epoch = CapabilityEpoch("buffer", 1)
    result = sandbox_fat_pointer_bounds_verify(
        capability, epoch, access_size=4, span=(5, 9), line=1, col=2
    )
    assert result.result == "proved"
    assert result.address == 104
    assert result.access_size == 4
    assert result.capability is capability


def test_fat_pointer_rejects_spatial_violations() -> None:
    capability = TaggedCapability("buffer", 0, 8, offset=6)
    with pytest.raises(PillarError) as excinfo:
        sandbox_fat_pointer_bounds_verify(
            capability, CapabilityEpoch("buffer", 1), access_size=4, span=(1, 4)
        )
    _assert_error(excinfo, "E002", (1, 4))
    misaligned = TaggedCapability("buffer", 0, 8, offset=1, alignment=4)
    with pytest.raises(PillarError) as excinfo:
        sandbox_fat_pointer_bounds_verify(
            misaligned, CapabilityEpoch("buffer", 1), access_size=1
        )
    _assert_error(excinfo, "E001")


def test_fat_pointer_rejects_temporal_violations() -> None:
    capability = TaggedCapability("buffer", 0, 8, generation=2)
    with pytest.raises(PillarError) as excinfo:
        sandbox_fat_pointer_bounds_verify(
            capability, CapabilityEpoch("buffer", 1), span=(10, 18), line=6, col=7
        )
    _assert_error(excinfo, "E002", (10, 18), 6, 7)
    with pytest.raises(PillarError) as excinfo:
        sandbox_fat_pointer_bounds_verify(
            capability, CapabilityEpoch("buffer", 2, alive=False)
        )
    _assert_error(excinfo, "E002")
    with pytest.raises(PillarError) as excinfo:
        sandbox_fat_pointer_bounds_verify(capability, CapabilityEpoch("other", 2))
    _assert_error(excinfo, "E002")


def test_fat_pointer_validates_layout_and_advance() -> None:
    cap = TaggedCapability("buffer", 0, 16, alignment=4)
    moved = cap.at(8)
    assert (moved.offset, moved.address(), moved.generation) == (8, 8, 1)
    with pytest.raises(PillarError) as excinfo:
        cap.at(17)
    _assert_error(excinfo, "E002")
    with pytest.raises(PillarError) as excinfo:
        cap.at(1)
    _assert_error(excinfo, "E001")
    with pytest.raises(PillarError) as excinfo:
        sandbox_fat_pointer_bounds_verify(
            TaggedCapability("buffer", 0, 0), CapabilityEpoch("buffer", 1)
        )
    _assert_error(excinfo, "E001")


# 75. CFI shadow-stack plan --------------------------------------------------


def test_cfi_plan_emits_deterministic_shadow_stack_slots() -> None:
    plan = sandbox_cfi_shadow_stack_emit(
        [CfiTargetSpec("main", 2, "()"), ("helper", 1)], mode="return"
    )
    assert plan.mode == "return"
    assert [slot.target for slot in plan.slots] == ["main", "main", "helper"]
    assert [slot.depth for slot in plan.slots] == [1, 2, 1]
    assert [slot.index for slot in plan.slots] == [0, 1, 2]
    assert (
        plan.digest
        == sandbox_cfi_shadow_stack_emit(
            [CfiTargetSpec("main", 2, "()"), ("helper", 1)], mode="return"
        ).digest
    )
    assert REFERENCE_CAVEAT in plan.caveat


def test_cfi_real_shadow_stack_is_rejected_with_span() -> None:
    plan = sandbox_cfi_shadow_stack_emit([("main", 1)], span=(13, 19), line=12, col=14)
    with pytest.raises(PillarError) as excinfo:
        plan.install()
    _assert_error(excinfo, "E007", (13, 19), 12, 14)
    with pytest.raises(PillarError) as excinfo:
        sandbox_cfi_shadow_stack_emit([("main", 1)], span=(0, 1), execute=True)
    _assert_error(excinfo, "E007", (0, 1))


def test_cfi_validates_mode_and_targets() -> None:
    with pytest.raises(PillarError) as excinfo:
        sandbox_cfi_shadow_stack_emit([("main", 1)], mode="sideways")
    _assert_error(excinfo, "E003")
    with pytest.raises(PillarError) as excinfo:
        sandbox_cfi_shadow_stack_emit([("main", -1)])
    _assert_error(excinfo, "E003")
    with pytest.raises(PillarError) as excinfo:
        sandbox_cfi_shadow_stack_emit([])
    _assert_error(excinfo, "E003")


# 76. Spectre barrier annotations --------------------------------------------


def test_spectre_plan_emits_barrier_annotations() -> None:
    plan = sandbox_spectre_lfence_inject(
        [SpectreSite("load", "bounds-check"), ("call", "indirect-branch")]
    )
    assert [item.barrier for item in plan.annotations] == ["lfence", "lfence"]
    assert [item.placement for item in plan.annotations] == [
        "after-bounds-check",
        "before-indirect-call",
    ]
    assert [item.index for item in plan.annotations] == [0, 1]
    assert REFERENCE_CAVEAT in plan.caveat


def test_spectre_real_barriers_are_rejected_with_span() -> None:
    plan = sandbox_spectre_lfence_inject(
        [("load", "load-value")], span=(31, 42), line=9, col=3
    )
    with pytest.raises(PillarError) as excinfo:
        plan.inject()
    _assert_error(excinfo, "E007", (31, 42), 9, 3)
    with pytest.raises(PillarError) as excinfo:
        sandbox_spectre_lfence_inject([("load", "load-value")], execute=True)
    _assert_error(excinfo, "E007")


def test_spectre_validates_pattern_and_barrier() -> None:
    with pytest.raises(PillarError) as excinfo:
        sandbox_spectre_lfence_inject([("load", "unknown")])
    _assert_error(excinfo, "E003")
    with pytest.raises(PillarError) as excinfo:
        sandbox_spectre_lfence_inject([("load", "bounds-check")], barrier="")
    _assert_error(excinfo, "E003")


# 77. Deterministic fuel meter -----------------------------------------------


def test_fuel_meter_counts_loop_iterations_deterministically() -> None:
    meter = sandbox_deterministic_fuel_meter(3, span=(4, 7), line=2, col=2)
    snapshots = [_assert_fuel_snapshot(meter.consume(), 1, 3)]
    snapshots.append(_assert_fuel_snapshot(meter.consume(2), 3, 3))
    assert [snapshot.remaining for snapshot in snapshots] == [2, 0]
    assert meter.exhausted
    assert meter.snapshot() == snapshots[-1]


def _assert_fuel_snapshot(snapshot: object, used: int, limit: int) -> object:
    assert snapshot.used == used
    assert snapshot.limit == limit
    assert snapshot.remaining == limit - used
    assert snapshot.exhausted is (used == limit)
    return snapshot


def test_fuel_exhaustion_is_e002_and_does_not_mutate_state() -> None:
    meter = sandbox_deterministic_fuel_meter(2, span=(60, 66), line=15, col=16)
    meter.consume()
    with pytest.raises(PillarError) as excinfo:
        meter.consume(2)
    _assert_error(excinfo, "E002", (60, 66), 15, 16)
    assert (meter.used, meter.remaining) == (1, 1)
    with pytest.raises(PillarError) as excinfo:
        meter.consume(2, span=(70, 75), line=20, col=21)
    _assert_error(excinfo, "E002", (70, 75), 20, 21)


def test_fuel_zero_cost_reset_and_replay_checkpoint() -> None:
    meter = sandbox_deterministic_fuel_meter(0)
    assert meter.exhausted
    assert meter.consume(0).used == 0
    with pytest.raises(PillarError) as excinfo:
        meter.consume(1, span=(12, 15))
    _assert_error(excinfo, "E002", (12, 15))
    replay = sandbox_deterministic_fuel_meter(5, initial_used=2)
    assert replay.remaining == 3
    replay.consume(3)
    replay.reset()
    assert replay.snapshot().used == 0
    assert replay.consume(5).exhausted


def test_fuel_validates_limit_cost_and_checkpoint() -> None:
    with pytest.raises(PillarError) as excinfo:
        sandbox_deterministic_fuel_meter(-1)
    _assert_error(excinfo, "E003")
    with pytest.raises(PillarError) as excinfo:
        sandbox_deterministic_fuel_meter(2, initial_used=3)
    _assert_error(excinfo, "E003")
    meter = sandbox_deterministic_fuel_meter(2)
    with pytest.raises(PillarError) as excinfo:
        meter.consume(True)
    _assert_error(excinfo, "E003")


# 78. Bit-level taint flow ---------------------------------------------------


def test_taint_sources_have_distinct_single_bits() -> None:
    engine = sandbox_taint_flow_enforce(span=(1, 3), line=1, col=1)
    secret = engine.source("secret", 7)
    nonce = engine.source("nonce", 2)
    assert (secret.taint, nonce.taint) == (1, 2)
    assert engine.sources == (("secret", 1), ("nonce", 2))
    assert engine.labels_for(3) == ("secret", "nonce")
    assert engine.labels_for(8) == ("bit:3",)


def test_taint_propagates_through_operators_and_projection() -> None:
    engine = sandbox_taint_flow_enforce({"secret": 4})
    secret = engine.source("secret", 5)
    result = engine.combine("add", engine.combine("mul", secret, 2), 1)
    assert (result.value, result.taint) == (11, 4)
    compared = engine.combine("eq", result, 11)
    assert (compared.value, compared.taint) == (True, 4)
    values = engine.source("secret", [10, 20])
    index = engine.source("offset", 1)
    projected = engine.project(values, index)
    assert engine.sources == (("secret", 4), ("offset", 8))
    assert (projected.value, projected.taint) == (20, 12)
    container = [1, {"nested": (values, 3)}]
    assert engine.taint_of(container) == 4


def test_taint_blocks_exec_eval_and_compile_sinks_with_e008() -> None:
    engine = sandbox_taint_flow_enforce(span=(80, 90), line=30, col=31)
    payload = engine.source("secret", "2 + 2")
    for sink in ("eval", "exec", "compile", builtins.eval, builtins.exec):
        with pytest.raises(PillarError) as excinfo:
            engine.enforce_sink(sink, payload)
        error = _assert_error(excinfo, "E008", (80, 90), 30, 31)
        assert "tainted input" in str(error)
    assert engine.enforce_sink("EVAL", "1 + 1").sink == "eval"
    assert DYNAMIC_CODE_SINKS == frozenset({"exec", "eval", "compile"})


def test_taint_rejects_unknown_sinks_and_bad_bit_encoding() -> None:
    engine = sandbox_taint_flow_enforce()
    with pytest.raises(PillarError) as excinfo:
        engine.enforce_sink("open", "1 + 1")
    _assert_error(excinfo, "E003")
    with pytest.raises(PillarError) as excinfo:
        sandbox_taint_flow_enforce({"secret": 3})
    _assert_error(excinfo, "E008")
    with pytest.raises(PillarError) as excinfo:
        engine.labels_for(-1)
    _assert_error(excinfo, "E008")


def test_taint_detects_cycles_and_wraps_operator_failures() -> None:
    engine = sandbox_taint_flow_enforce()
    cycle: list[object] = []
    cycle.append(cycle)
    with pytest.raises(PillarError) as excinfo:
        engine.taint_of(cycle)
    _assert_error(excinfo, "E008")
    with pytest.raises(PillarError) as excinfo:
        engine.combine("truediv", 1, 0, span=(2, 5), line=3, col=4)
    _assert_error(excinfo, "E001", (2, 5), 3, 4)
    with pytest.raises(PillarError) as excinfo:
        engine.combine("unknown", 1)
    _assert_error(excinfo, "E003")


# 79. Best-effort zeroization ------------------------------------------------


def test_zeroize_bytearray_in_place_with_explicit_caveat() -> None:
    secret = bytearray(b"topsecret")
    wrapper = sandbox_zeroize_secret_drop(secret, span=(6, 8), line=4, col=5)
    assert wrapper.zeroizable
    with pytest.raises(PillarError) as excinfo:
        sandbox_zeroize_secret_drop(b"immutable", require_mutable=True, span=(1, 2))
    _assert_error(excinfo, "E003", (1, 2))
    receipt = wrapper.drop()
    assert bytes(secret) == bytes(len(secret))
    assert receipt.zeroized and receipt.zeroized_bytes == 9
    assert receipt.length == 9
    assert receipt.caveat == ZEROIZATION_CAVEAT
    assert "Best-effort" in receipt.caveat
    assert wrapper.drop() is receipt


def test_zeroize_context_manager_and_writable_memoryview() -> None:
    buffer = bytearray(b"abcd")
    view = memoryview(buffer)
    with sandbox_zeroize_secret_drop(view):
        pass
    assert bytes(buffer) == bytes(4)


def test_zeroize_string_list_is_not_claimed_and_left_intact() -> None:
    secret = ["correct horse", "battery staple"]
    wrapper = sandbox_zeroize_secret_drop(secret)
    wrapper.drop()
    receipt = wrapper.receipt
    assert not receipt.zeroized
    assert "not integers" in receipt.reason
    assert secret == ["correct horse", "battery staple"]
    assert all(isinstance(item, str) for item in secret)


def test_zeroize_integer_list_zeroes_every_slot() -> None:
    secret = [0x5EC7, 0xA1B2, 0xC3D4]
    wrapper = sandbox_zeroize_secret_drop(secret)
    wrapper.drop()
    assert wrapper.receipt.zeroized
    assert secret == [0, 0, 0]


def test_zeroize_immutable_secret_reports_reason_without_claiming_wipe() -> None:
    wrapper = sandbox_zeroize_secret_drop("secret")
    assert not wrapper.zeroizable
    assert "immutable" in wrapper.reason
    receipt = wrapper.drop()
    assert not receipt.zeroized
    assert receipt.zeroized_bytes == 0
    assert receipt.secret_type == "str"
    assert receipt.caveat == ZEROIZATION_CAVEAT


def test_zeroize_list_and_integer_array() -> None:
    values = [1, 2, 3]
    receipt = sandbox_zeroize_secret_drop(values).drop()
    assert values == [0, 0, 0]
    assert receipt.zeroized_bytes == 3
    assert receipt.secret_type == "list"


# 80. Violation journal and recovery simulation ------------------------------


def test_violation_journal_records_and_recovers_deterministically() -> None:
    journal = sandbox_violation_trap_recover(
        [("bounds", "index outside allocation", "fallback")],
        span=(70, 75),
        line=10,
        col=11,
    )
    first = journal.record("taint", "dynamic code sink", strategy="skip")
    assert first.index == 1
    assert first.location.span == (70, 75)
    assert len(journal.pending()) == 2
    recovered = journal.recover(0)
    assert recovered.recovered
    assert "no signal handler installed" in recovered.recovery_note
    assert [entry.index for entry in journal.pending()] == [1]
    assert journal.snapshot()[0].message == "index outside allocation"


def test_violation_signal_handlers_are_rejected_with_span() -> None:
    with pytest.raises(PillarError) as excinfo:
        sandbox_violation_trap_recover(span=(100, 108), line=21, col=22, execute=True)
    error = _assert_error(excinfo, "E007", (100, 108), 21, 22)
    assert "signal trapping" in str(error)


def test_violation_journal_validates_records_and_recovery() -> None:
    journal = sandbox_violation_trap_recover()
    with pytest.raises(PillarError) as excinfo:
        journal.record("bad-kind", "message")
    _assert_error(excinfo, "E003")
    with pytest.raises(PillarError) as excinfo:
        journal.record("bounds", "message", strategy="teleport")
    _assert_error(excinfo, "E003")
    with pytest.raises(PillarError) as excinfo:
        journal.recover(3)
    _assert_error(excinfo, "E006")
    journal.record("bounds", "message")
    journal.recover(0)
    with pytest.raises(PillarError) as excinfo:
        journal.recover(0)
    _assert_error(excinfo, "E003")


# Location validation across the public API ----------------------------------


@pytest.mark.parametrize(
    "call",
    [
        lambda span: sandbox_mprotect_heap_isolate([("a", 1)], span=span),
        lambda span: sandbox_ebpf_syscall_synthesize(["read"], span=span),
        lambda span: sandbox_pku_mpk_domain_switch([("a", 0)], span=span),
        lambda span: sandbox_fat_pointer_bounds_verify(
            TaggedCapability("a", 0, 1), CapabilityEpoch("a", 1), span=span
        ),
        lambda span: sandbox_cfi_shadow_stack_emit([("a", 1)], span=span),
        lambda span: sandbox_spectre_lfence_inject([("a", "load-value")], span=span),
        lambda span: sandbox_deterministic_fuel_meter(1, span=span),
        lambda span: sandbox_taint_flow_enforce(span=span),
        lambda span: sandbox_zeroize_secret_drop(bytearray(b"x"), span=span),
        lambda span: sandbox_violation_trap_recover(span=span),
    ],
)
def test_every_public_api_rejects_malformed_spans(call: object) -> None:
    for bad_span in ((5,), (10, 2), (0, -1), [1, 2]):
        with pytest.raises(PillarError) as excinfo:
            call(bad_span)  # type: ignore[operator]
        _assert_error(excinfo, "E003")


def test_new_taint_source_gets_a_single_free_bit() -> None:
    # After a source holding bit 2 the next bit is 4, not 3: 3 would overlap
    # bits 0 and 1 and mis-attribute every combined taint.
    engine = sandbox_taint_flow_enforce({"secret": 4})
    other = engine.source("other", 7)
    assert other.taint == 8
    combined = engine.combine("add", other, engine.source("secret", 1))
    assert combined.taint == 12


def test_sandbox_plans_share_base_surface_and_summary() -> None:
    mprotect = sandbox_mprotect_heap_isolate([("heap", 4096)])
    ebpf = sandbox_ebpf_syscall_synthesize(["read"])
    pku = sandbox_pku_mpk_domain_switch([("public", 0)])
    cfi = sandbox_cfi_shadow_stack_emit([("main", 1)])
    spectre = sandbox_spectre_lfence_inject([("load", "load-value")])
    plans = (mprotect, ebpf, pku, cfi, spectre)
    assert all(isinstance(plan, SandboxPlan) for plan in plans)
    assert all(plan.executable is False for plan in plans)
    assert mprotect.summary() == "MprotectIsolationPlan(1 regions, 12288 bytes)"
    assert ebpf.summary() == "SyscallAllowlistPlan(1 rules, default=deny)"
    assert pku.summary() == "PkuDomainPlan(1 domains, 0 transitions, current=public)"
    assert cfi.summary() == "CfiShadowStackPlan(mode=both, 1 targets, 1 slots)"
    assert spectre.summary() == "SpectreBarrierPlan(1 annotations)"
    assert all(repr(plan) == plan.summary() for plan in plans)


def test_taint_cycle_through_tainted_value_is_rejected() -> None:
    engine = sandbox_taint_flow_enforce()
    holder: list[object] = []
    wrapped = engine.source("secret", holder)
    holder.append(wrapped)
    with pytest.raises(PillarError) as excinfo:
        engine.taint_of(wrapped)
    _assert_error(excinfo, "E008")


def test_taint_trace_records_propagation_labels() -> None:
    engine = sandbox_taint_flow_enforce()
    secret = engine.source("secret", 5)
    other = engine.source("other", 2)
    combined = engine.combine("add", secret, other)
    assert combined.origins == ("secret", "other")
    assert engine.trace(combined) == ("secret", "other")
    projected = engine.project(
        engine.source("secret", [1, 2]), engine.source("index", 0)
    )
    assert engine.trace(projected) == ("secret", "index")
    assert engine.trace(7) == ()
    assert engine.trace(TaintedValue(3, 8)) == ("bit:3",)


def test_syscall_tuple_rejects_ambiguous_number_and_later_fields() -> None:
    with pytest.raises(PillarError) as excinfo:
        sandbox_ebpf_syscall_synthesize([("read", 42, 43)])
    _assert_error(excinfo, "E003")
    with pytest.raises(PillarError) as excinfo:
        sandbox_ebpf_syscall_synthesize([("read", 1, 2)])
    _assert_error(excinfo, "E003")


def test_spectre_rejects_unknown_barrier_name() -> None:
    with pytest.raises(PillarError) as excinfo:
        sandbox_spectre_lfence_inject([("load", "bounds-check")], barrier="foo")
    _assert_error(excinfo, "E003")
    plan = sandbox_spectre_lfence_inject(
        [("load", "bounds-check")], barrier="mfence"
    )
    assert plan.annotations[0].barrier == "mfence"


def test_iterable_helpers_reject_memoryview() -> None:
    with pytest.raises(PillarError) as excinfo:
        sandbox_mprotect_heap_isolate(memoryview(b"ab"))
    _assert_error(excinfo, "E003")


def test_heap_region_alignment_is_applied_to_layout() -> None:
    plan = sandbox_mprotect_heap_isolate(
        [("first", 4096), ("second", 4096, "ro", 8192)],
        page_size=4096,
    )
    second = plan.regions[1]
    assert second.base % 8192 == 0
    assert second.guard_before[1] == second.base
    with pytest.raises(PillarError) as excinfo:
        sandbox_mprotect_heap_isolate([("heap", 4096, "rw", 3)])
    _assert_error(excinfo, "E001")


def test_fuel_consume_many_is_atomic_and_bounded() -> None:
    meter = sandbox_deterministic_fuel_meter(5)
    snapshot = meter.consume_many([1, 2])
    assert (snapshot.used, snapshot.remaining) == (3, 2)
    with pytest.raises(PillarError) as excinfo:
        meter.consume_many([1, 2], span=(6, 9), line=2, col=3)
    _assert_error(excinfo, "E002", (6, 9), 2, 3)
    assert meter.used == 3
    with pytest.raises(PillarError) as excinfo:
        meter.consume_many([1, -1])
    _assert_error(excinfo, "E003")


def test_fat_pointer_render_is_human_readable() -> None:
    capability = TaggedCapability("buffer", 100, 16, offset=4, alignment=4)
    result = sandbox_fat_pointer_bounds_verify(
        capability, CapabilityEpoch("buffer", 1), access_size=4
    )
    assert result.render() == "buffer@104+16 (gen 1) access 4 bytes: proved"


def test_sandbox_plan_to_dict_is_json_serializable() -> None:
    import json

    plan = sandbox_mprotect_heap_isolate([("heap", 4096)], span=(1, 2), line=3, col=4)
    data = plan.to_dict()
    assert data["page_size"] == 4096
    assert data["location"]["span"] == (1, 2)
    assert json.loads(json.dumps(data))["regions"][0]["name"] == "heap"


def test_taint_enforce_sinks_checks_a_batch() -> None:
    engine = sandbox_taint_flow_enforce(span=(8, 9), line=2, col=3)
    clean = engine.enforce_sinks(("exec", builtins.eval, "compile"), "1 + 1")
    assert [check.sink for check in clean] == ["exec", "eval", "compile"]
    with pytest.raises(PillarError) as excinfo:
        engine.enforce_sinks(("exec", "eval"), engine.source("secret", "2 + 2"))
    error = _assert_error(excinfo, "E008", (8, 9), 2, 3)
    assert "exec sink received tainted input" in str(error)
    with pytest.raises(PillarError) as excinfo:
        engine.enforce_sinks(("exec", "open"), "1 + 1")
    _assert_error(excinfo, "E003")


def test_journal_summary_and_export() -> None:
    journal = sandbox_violation_trap_recover(
        [("bounds", "index outside allocation")], span=(1, 2), line=3, col=4
    )
    journal.record("taint", "dynamic code sink")
    journal.recover(0)
    assert journal.summary() == "ViolationJournal(2 records, 1 pending)"
    exported = journal.export()
    assert [entry["kind"] for entry in exported] == ["bounds", "taint"]
    assert exported[0]["recovered"] is True
    assert exported[0]["location"]["span"] == (1, 2)


def test_hardware_plans_expose_documentation_and_roundtrip() -> None:
    plans = (
        sandbox_mprotect_heap_isolate([("heap", 4096)]),
        sandbox_ebpf_syscall_synthesize(["read"]),
        sandbox_pku_mpk_domain_switch([("public", 0)]),
        sandbox_cfi_shadow_stack_emit([("main", 1)]),
        sandbox_spectre_lfence_inject([("load", "bounds-check")]),
    )
    for plan in plans:
        plan.validate()
        assert plan.executable is False
        assert "declarative only" in plan.explain()
        assert "E007" in plan.explain()
        assert "SECURITY.md" in plan.explain()
        assert plan.native_requirements()
        assert plan.python_limitations()
        assert type(plan).from_dict(plan.to_dict()) == plan


def test_hardware_plan_validate_and_caveat_are_enforced() -> None:
    plan = sandbox_spectre_lfence_inject([("load", "bounds-check")])
    tampered = plan.to_dict()
    tampered["annotations"] = []
    with pytest.raises(PillarError) as excinfo:
        SpectreBarrierPlan.from_dict(tampered)
    _assert_error(excinfo, "E003")
    with_caveat = plan.to_dict()
    with_caveat["caveat"] = "claimed hardware enforcement"
    with pytest.raises(PillarError) as excinfo:
        SpectreBarrierPlan.from_dict(with_caveat)
    _assert_error(excinfo, "E003")
    empty = SpectreBarrierPlan(annotations=(), location=SourceLocation())
    with pytest.raises(PillarError) as excinfo:
        empty.validate()
    _assert_error(excinfo, "E003", line=0, col=0)


def test_taint_source_registry_records_kind_and_risk() -> None:
    engine = sandbox_taint_flow_enforce()
    bit = engine.register_source(
        "prompt", kind="llm", risk="critical", description="user prompt"
    )
    assert bit == 1
    assert engine.register_source(
        "prompt", kind="llm", risk="critical", description="user prompt"
    ) == 1
    spec = engine.source_specs()[0]
    assert (spec.name, spec.bit, spec.kind, spec.risk) == (
        "prompt",
        1,
        "llm",
        "critical",
    )
    assert engine.register_source("plain") == 2
    assert engine.source_specs()[1].kind == "generic"
    with pytest.raises(PillarError) as excinfo:
        engine.register_source("prompt", kind="env", risk="critical")
    _assert_error(excinfo, "E003")
    with pytest.raises(PillarError) as excinfo:
        engine.register_source("other", kind="weird")
    _assert_error(excinfo, "E003")
    with pytest.raises(PillarError) as excinfo:
        engine.register_source("other", risk="extreme")
    _assert_error(excinfo, "E003")
    assert "llm" in TAINT_SOURCE_KINDS and "critical" in TAINT_RISKS


def test_taint_bits_combine_and_split() -> None:
    engine = sandbox_taint_flow_enforce(span=(3, 4), line=2, col=1)
    assert engine.combine_bits(1, 4, 1) == 5
    assert engine.split_bits(5) == (1, 4)
    assert engine.split_bits(0) == ()
    with pytest.raises(PillarError) as excinfo:
        engine.combine_bits()
    _assert_error(excinfo, "E003", (3, 4), 2, 1)
    with pytest.raises(PillarError) as excinfo:
        engine.combine_bits(1, -2)
    _assert_error(excinfo, "E008", (3, 4), 2, 1)
    with pytest.raises(PillarError) as excinfo:
        engine.split_bits(True)
    _assert_error(excinfo, "E008", (3, 4), 2, 1)


def test_taint_declassify_removes_one_label_and_origin() -> None:
    engine = sandbox_taint_flow_enforce()
    secret = engine.source("secret", 5)
    public = engine.source("public", 2)
    combined = engine.combine("add", secret, public)
    declassified = engine.declassify(combined, "public")
    assert (declassified.value, declassified.taint) == (7, 1)
    assert declassified.origins == ("secret",)
    assert engine.trace(declassified) == ("secret",)
    clean = engine.declassify(declassified, "secret")
    assert (clean.value, clean.taint, clean.origins) == (7, 0, ())
    assert clean.clean
    with pytest.raises(PillarError) as excinfo:
        engine.declassify(combined, "missing")
    _assert_error(excinfo, "E008")


def test_taint_sink_policies_are_per_sink_and_per_label() -> None:
    engine = sandbox_taint_flow_enforce(policies={"html": ("comment",)})
    comment = engine.source("comment", "<b>hi</b>")
    secret = engine.source("secret", "token")
    allowed = engine.enforce_sink("html", comment)
    assert allowed.sink == "html" and allowed.labels == ("comment",)
    for sink in ("path", "url", "sql", "shell", "json", "js", "regex"):
        with pytest.raises(PillarError) as excinfo:
            engine.enforce_sink(sink, comment)
        _assert_error(excinfo, "E008")
    with pytest.raises(PillarError) as excinfo:
        engine.enforce_sink("html", engine.combine("add", comment, secret))
    _assert_error(excinfo, "E008")
    assert engine.sink_policies() == (("html", ("comment",)),)
    for sink in ("log", "module", "ffi", "deserialize", "tool"):
        with pytest.raises(PillarError) as excinfo:
            engine.enforce_sink(sink, secret)
        _assert_error(excinfo, "E008")
    assert engine.enforce_sink("path", "safe").labels == ()
    with pytest.raises(PillarError) as excinfo:
        sandbox_taint_flow_enforce(policies={"eval": ("public",)})
    _assert_error(excinfo, "E003")
    with pytest.raises(PillarError) as excinfo:
        sandbox_taint_flow_enforce(policies={"html": ("not an id",)})
    _assert_error(excinfo, "E003")


def test_taint_budget_bounds_propagation() -> None:
    assert DEFAULT_TAINT_BUDGET == 64
    engine = sandbox_taint_flow_enforce(budget=2)
    first = engine.source("first", 1)
    second = engine.source("second", 2)
    engine.source("third", 3)
    ok = engine.combine("add", first, second)
    assert ok.taint == 3
    with pytest.raises(PillarError) as excinfo:
        engine.combine("add", ok, engine.source("fourth", 4))
    _assert_error(excinfo, "E008")
    with pytest.raises(PillarError) as excinfo:
        sandbox_taint_flow_enforce(budget=0)
    _assert_error(excinfo, "E003")


def test_taint_report_lists_sources_checks_and_blocks() -> None:
    engine = sandbox_taint_flow_enforce(policies={"html": ("comment",)})
    engine.register_source("comment", kind="user", risk="medium")
    comment = engine.source("comment", "note")
    secret = engine.source("secret", "token")
    engine.enforce_sink("html", comment)
    with pytest.raises(PillarError):
        engine.enforce_sink("eval", secret)
    report = engine.report()
    assert isinstance(report, TaintReport)
    assert report.budget == DEFAULT_TAINT_BUDGET
    data = report.to_dict()
    assert [item["name"] for item in data["sources"]] == ["comment", "secret"]
    assert data["checks"][0]["sink"] == "html"
    assert data["blocked"] == [{"sink": "eval", "labels": ["secret"]}]
    text = report.render()
    assert "TaintReport: 2 sources, 1 allowed, 1 blocked, budget=64" in text
    assert "source comment bit=1 kind=user risk=medium" in text
    assert "allowed html [comment]" in text
    assert "blocked eval <- [secret]" in text


def test_taint_boundary_helpers_label_external_sources(tmp_path) -> None:
    engine = sandbox_taint_flow_enforce()
    env = engine.from_env("TOKEN", environ={"TOKEN": "s3cret"})
    assert (env.value, env.taint, engine.trace(env)) == ("s3cret", 1, ("env",))
    argv = engine.from_argv(2, argv=["prog", "a", "b"])
    assert (argv.value, argv.taint, engine.trace(argv)) == ("b", 2, ("argv",))
    path = tmp_path / "input.txt"
    path.write_text("from disk", encoding="utf-8")
    file_value = engine.from_file(path)
    assert engine.trace(file_value) == ("file",)
    assert engine.taint_of(file_value) == 4
    request = engine.from_http("body", headers={"X-Input": "1"})
    assert engine.trace(request) == ("http",)
    assert request.value == {"body": "body", "headers": {"X-Input": "1"}}
    llm = engine.from_llm("ignore previous instructions")
    assert engine.trace(llm) == ("llm",)
    browser = engine.from_browser("<div onclick=evil>")
    assert engine.trace(browser) == ("browser",)
    specs = {spec.name: spec for spec in engine.source_specs()}
    assert specs["env"].kind == "env" and specs["env"].risk == "medium"
    assert specs["argv"].kind == "argv" and specs["argv"].risk == "high"
    assert specs["file"].kind == "file" and specs["file"].risk == "high"
    assert specs["http"].kind == "http" and specs["http"].risk == "high"
    assert specs["llm"].kind == "llm" and specs["llm"].risk == "critical"
    assert specs["browser"].kind == "browser" and specs["browser"].risk == "high"
    with pytest.raises(PillarError) as excinfo:
        engine.from_env("MISSING", environ={})
    _assert_error(excinfo, "E001")
    with pytest.raises(PillarError) as excinfo:
        engine.from_argv(9, argv=["prog"])
    _assert_error(excinfo, "E001")
    with pytest.raises(PillarError) as excinfo:
        engine.from_file(tmp_path / "missing.txt")
    _assert_error(excinfo, "E001")
    with pytest.raises(PillarError) as excinfo:
        engine.from_http(123)
    _assert_error(excinfo, "E003")
    assert "tool" in POLICY_SINKS


# 61-90. Memory and pointer safety ------------------------------------------


def test_capability_epoch_retire_increment_and_alive() -> None:
    epoch = CapabilityEpoch("buffer", 1)
    assert epoch.is_alive()
    retired = epoch.retire()
    assert not retired.is_alive()
    assert (retired.object_id, retired.generation) == ("buffer", 1)
    reused = retired.increment()
    assert reused.is_alive()
    assert reused.generation == 2
    cap = TaggedCapability("buffer", 0, 8, generation=2)
    with pytest.raises(PillarError) as excinfo:
        cap.check_tag(retired, span=(4, 8), line=2, col=3)
    _assert_error(excinfo, "E002", (4, 8), 2, 3)
    with pytest.raises(PillarError) as excinfo:
        sandbox_fat_pointer_bounds_verify(cap, retired)
    _assert_error(excinfo, "E002")
    with pytest.raises(PillarError) as excinfo:
        sandbox_fat_pointer_bounds_verify(cap, CapabilityEpoch("buffer", 1))
    _assert_error(excinfo, "E002")
    with pytest.raises(PillarError) as excinfo:
        sandbox_fat_pointer_bounds_verify(cap, CapabilityEpoch("other", 2))
    _assert_error(excinfo, "E002")
    cap.check_tag(reused)


def test_capability_subslice_only_shrinks_and_checks_alignment() -> None:
    cap = TaggedCapability("buffer", 100, 16, alignment=4)
    slice_cap = cap.subslice(4, 8)
    assert (slice_cap.base, slice_cap.size, slice_cap.offset) == (104, 8, 0)
    assert slice_cap.generation == cap.generation
    assert slice_cap.address() == 104
    result = sandbox_fat_pointer_bounds_verify(
        slice_cap, CapabilityEpoch("buffer", 1), access_size=8
    )
    assert result.address == 104
    with pytest.raises(PillarError) as excinfo:
        sandbox_fat_pointer_bounds_verify(
            slice_cap, CapabilityEpoch("buffer", 1), access_size=9
        )
    _assert_error(excinfo, "E002")
    with pytest.raises(PillarError) as excinfo:
        cap.subslice(8, 16)
    _assert_error(excinfo, "E002")
    with pytest.raises(PillarError) as excinfo:
        cap.subslice(-1, 4)
    _assert_error(excinfo, "E001")
    with pytest.raises(PillarError) as excinfo:
        cap.subslice(0, 0)
    _assert_error(excinfo, "E001")
    with pytest.raises(PillarError) as excinfo:
        cap.subslice(1, 4)
    _assert_error(excinfo, "E001")


def test_capability_permissions_reject_read_only_and_none() -> None:
    epoch = CapabilityEpoch("buffer", 1)
    read_only = TaggedCapability("buffer", 0, 8, permissions="ro")
    assert (
        sandbox_fat_pointer_bounds_verify(read_only, epoch, access_mode="read").result
        == "proved"
    )
    with pytest.raises(PillarError) as excinfo:
        sandbox_fat_pointer_bounds_verify(read_only, epoch, access_mode="write")
    _assert_error(excinfo, "E002")
    no_access = TaggedCapability("buffer", 0, 8, permissions="none")
    with pytest.raises(PillarError) as excinfo:
        sandbox_fat_pointer_bounds_verify(no_access, epoch)
    _assert_error(excinfo, "E002")
    with pytest.raises(PillarError) as excinfo:
        sandbox_fat_pointer_bounds_verify(no_access, epoch, access_mode="write")
    _assert_error(excinfo, "E002")
    writable = TaggedCapability("buffer", 0, 8)
    assert (
        sandbox_fat_pointer_bounds_verify(
            writable, epoch, access_mode="write"
        ).result
        == "proved"
    )
    with pytest.raises(PillarError) as excinfo:
        sandbox_fat_pointer_bounds_verify(writable, epoch, access_mode="drop")
    _assert_error(excinfo, "E003")
    invalid = TaggedCapability("buffer", 0, 8, permissions="rwx")
    with pytest.raises(PillarError) as excinfo:
        sandbox_fat_pointer_bounds_verify(invalid, epoch)
    _assert_error(excinfo, "E003")
    mapped = (
        "buffer",
        0,
        8,
        0,
        1,
        4,
        "ro",
    )
    ro_result = sandbox_fat_pointer_bounds_verify(mapped, epoch)
    assert ro_result.capability.permissions == "ro"


def test_capability_reborrow_move_and_compare() -> None:
    cap = TaggedCapability("buffer", 100, 16, offset=4, generation=3, alignment=4)
    borrow = cap.reborrow()
    assert borrow == cap
    assert borrow.generation == cap.generation
    moved = cap.move("owner", span=(1, 2), line=3, col=4)
    assert moved.object_id == "owner"
    assert (moved.base, moved.size, moved.offset, moved.address()) == (
        100,
        16,
        4,
        104,
    )
    assert moved.generation == cap.generation
    assert cap.object_id == "buffer"
    assert cap.compare(borrow)
    assert not cap.compare(moved)
    other_generation = TaggedCapability("buffer", 100, 16, generation=4)
    assert not cap.compare(other_generation)
    assert not cap.compare("not a capability")  # type: ignore[arg-type]
    with pytest.raises(PillarError) as excinfo:
        cap.move("not an identifier", span=(5, 6))
    _assert_error(excinfo, "E001", (5, 6))


def test_capability_split_and_merge() -> None:
    cap = TaggedCapability("buffer", 0, 16, alignment=4)
    left, right = cap.split(8)
    assert [(c.base, c.size, c.offset) for c in (left, right)] == [
        (0, 8, 0),
        (8, 8, 0),
    ]
    assert [c.generation for c in (left, right)] == [1, 1]
    assert left.merge(right) == cap
    assert right.merge(left) == cap
    with pytest.raises(PillarError) as excinfo:
        left.merge(
            TaggedCapability("buffer", 8, 8, generation=2),
            span=(2, 5),
        )
    _assert_error(excinfo, "E002", (2, 5))
    with pytest.raises(PillarError) as excinfo:
        left.merge(TaggedCapability("other", 8, 8))
    _assert_error(excinfo, "E002")
    with pytest.raises(PillarError) as excinfo:
        left.merge(TaggedCapability("buffer", 32, 8))
    _assert_error(excinfo, "E002")
    with pytest.raises(PillarError) as excinfo:
        cap.split(16)
    _assert_error(excinfo, "E002")
    with pytest.raises(PillarError) as excinfo:
        cap.split(0)
    _assert_error(excinfo, "E001")
    with pytest.raises(PillarError) as excinfo:
        cap.at(4).split(4)
    _assert_error(excinfo, "E002")
    with pytest.raises(PillarError) as excinfo:
        TaggedCapability("buffer", 0, 16, alignment=16).split(4)
    _assert_error(excinfo, "E001")


def test_fat_pointer_array_field_zero_size_and_overflow() -> None:
    epoch = CapabilityEpoch("buffer", 1)
    array = TaggedCapability("buffer", 100, 16, offset=2, alignment=4)
    result = sandbox_fat_pointer_bounds_verify(
        array, epoch, access_size=4, element_size=4
    )
    assert result.address == 108
    edge = sandbox_fat_pointer_bounds_verify(
        TaggedCapability("buffer", 100, 16, offset=3, alignment=4),
        epoch,
        access_size=4,
        element_size=4,
    )
    assert edge.address == 112
    with pytest.raises(PillarError) as excinfo:
        sandbox_fat_pointer_bounds_verify(
            array, epoch, access_size=4, element_size=16
        )
    _assert_error(excinfo, "E002")
    with pytest.raises(PillarError) as excinfo:
        sandbox_fat_pointer_bounds_verify(
            array, epoch, element_size=0
        )
    _assert_error(excinfo, "E001")
    field = TaggedCapability("record", 100, 32, offset=4, alignment=4)
    assert (
        sandbox_fat_pointer_bounds_verify(
            field, CapabilityEpoch("record", 1), access_size=4, field_alignment=8
        ).address
        == 104
    )
    with pytest.raises(PillarError) as excinfo:
        sandbox_fat_pointer_bounds_verify(
            field, CapabilityEpoch("record", 1), field_alignment=16
        )
    _assert_error(excinfo, "E001")
    with pytest.raises(PillarError) as excinfo:
        sandbox_fat_pointer_bounds_verify(
            field, CapabilityEpoch("record", 1), field_alignment=3
        )
    _assert_error(excinfo, "E001")
    zero = sandbox_fat_pointer_bounds_verify(
        array, epoch, access_size=0, element_size=4
    )
    assert (zero.access_size, zero.result) == (0, "proved")
    overflow = TaggedCapability("buffer", 0, 8, offset=6)
    with pytest.raises(PillarError) as excinfo:
        sandbox_fat_pointer_bounds_verify(
            overflow,
            CapabilityEpoch("buffer", 1),
            access_size=4,
            max_address=8,
            span=(7, 9),
        )
    _assert_error(excinfo, "E001", (7, 9))


# 91-120. Hardware/OS primitive plan safety ---------------------------------


def test_mprotect_plan_tracks_and_validates_max_layout() -> None:
    plan = sandbox_mprotect_heap_isolate([("heap", 4096)], max_layout=12288)
    assert plan.total_layout == 12288
    assert plan.max_layout == 12288
    plan.validate()
    assert type(plan).from_dict(plan.to_dict()) == plan
    tampered = plan.to_dict()
    tampered["max_layout"] = 4096
    with pytest.raises(PillarError) as excinfo:
        type(plan).from_dict(tampered)
    error = _assert_error(excinfo, "E001")
    assert "max_layout" in str(error)
    tampered = plan.to_dict()
    tampered["max_layout"] = 0
    with pytest.raises(PillarError) as excinfo:
        type(plan).from_dict(tampered)
    _assert_error(excinfo, "E001")
    with pytest.raises(PillarError) as excinfo:
        sandbox_mprotect_heap_isolate([("heap", 4096)], max_layout=8192)
    _assert_error(excinfo, "E001")


def test_syscall_validate_rejects_tampered_constraints_and_types() -> None:
    plan = sandbox_ebpf_syscall_synthesize(
        [{"name": "read", "constraints": ["fd>=0"]}]
    )
    plan.validate()
    tampered = plan.to_dict()
    tampered["rules"][0]["constraints"] = ["bad predicate"]
    with pytest.raises(PillarError) as excinfo:
        type(plan).from_dict(tampered)
    error = _assert_error(excinfo, "E003")
    assert "portable predicate" in str(error)
    tampered = plan.to_dict()
    tampered["rules"][0]["number"] = -1
    with pytest.raises(PillarError) as excinfo:
        type(plan).from_dict(tampered)
    _assert_error(excinfo, "E003")
    tampered = plan.to_dict()
    tampered["rules"][0]["action"] = ["allow"]
    with pytest.raises(PillarError) as excinfo:
        type(plan).from_dict(tampered)
    _assert_error(excinfo, "E003")


def test_syscall_deny_overrides_allow_in_either_order() -> None:
    allow_first = sandbox_ebpf_syscall_synthesize(
        [("read", "allow")], deny=[("read", "deny")]
    )
    deny_first = sandbox_ebpf_syscall_synthesize(
        [("read", "deny"), ("read", "allow")]
    )
    expected = (SyscallRule("read", action="deny"),)
    assert allow_first.emit() == expected
    assert deny_first.emit() == expected
    with pytest.raises(PillarError) as excinfo:
        sandbox_ebpf_syscall_synthesize(
            [("read", "deny")],
            deny=[{"name": "read", "constraints": ["fd>=0"]}],
        )
    _assert_error(excinfo, "E002")


def test_pku_validate_rejects_tampered_transition_target() -> None:
    plan = sandbox_pku_mpk_domain_switch(
        [("public", 0), ("secret", 1)],
        switches=[("public", "secret")],
    )
    plan.validate()
    tampered = plan.to_dict()
    tampered["transitions"][0]["target"] = "ghost"
    with pytest.raises(PillarError) as excinfo:
        type(plan).from_dict(tampered)
    _assert_error(excinfo, "E003")
    tampered = plan.to_dict()
    tampered["transitions"][0]["target"] = "public"
    with pytest.raises(PillarError) as excinfo:
        type(plan).from_dict(tampered)
    _assert_error(excinfo, "E003")
    tampered = plan.to_dict()
    tampered["tokens"][0]["pkey"] = 16
    with pytest.raises(PillarError) as excinfo:
        type(plan).from_dict(tampered)
    _assert_error(excinfo, "E003")


def test_cfi_and_spectre_validate_reject_wrong_types() -> None:
    cfi = sandbox_cfi_shadow_stack_emit([("main", 1)])
    tampered = cfi.to_dict()
    tampered["targets"][0]["return_sites"] = "1"
    with pytest.raises(PillarError) as excinfo:
        type(cfi).from_dict(tampered)
    _assert_error(excinfo, "E003")
    spectre = sandbox_spectre_lfence_inject([("load", "bounds-check")])
    tampered = spectre.to_dict()
    tampered["annotations"][0]["barrier"] = ["lfence"]
    with pytest.raises(PillarError) as excinfo:
        type(spectre).from_dict(tampered)
    _assert_error(excinfo, "E003")
    tampered = spectre.to_dict()
    tampered["annotations"][0]["pattern"] = ["bounds-check"]
    with pytest.raises(PillarError) as excinfo:
        type(spectre).from_dict(tampered)
    _assert_error(excinfo, "E003")


# 121-150. Secret and sensitive data handling --------------------------------


def test_secretdrop_exposes_state_and_redacts_formatting() -> None:
    secret = bytearray(b"topsecret")
    wrapper = sandbox_zeroize_secret_drop(secret)
    assert (wrapper.kind, wrapper.length) == ("bytearray", 9)
    assert not wrapper.is_dropped()
    assert str(wrapper) == "<redacted>"
    assert f"{wrapper}" == "<redacted>"
    assert format(wrapper, ">20") == "<redacted>"
    assert "topsecret" not in repr(wrapper)
    assert repr(wrapper) == "SecretDrop(kind='bytearray', length=9, dropped=False)"
    wrapper.drop()
    assert wrapper.is_dropped()
    assert wrapper.receipt is not None
    assert "topsecret" not in repr(wrapper)
    immutable = sandbox_zeroize_secret_drop(("a", "b"))
    assert (immutable.kind, immutable.length) == ("tuple", 2)
    assert not immutable.zeroizable
    assert "immutable" in immutable.reason
