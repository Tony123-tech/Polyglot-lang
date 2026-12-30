"""
Pytest plugin: merge all native SOURCES and compile once per session.

Test modules declare `SOURCES = {fn_name: source}` at module level.
`pytest_collection_modifyitems` merges every module's SOURCES, compiles
once, and exposes the resulting namespace via the `native_ns` fixture.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

import pytest

from _native_sources import (
    CARGO,
    collect_from_modules,
    compile_sources,
    ensure_root_on_path,
)

ensure_root_on_path()


_NATIVE_NS: dict[str, Any] | None = None


def pytest_addoption(parser):
    """The two opt-in speed switches, plus the knob that tunes verification.

    Both default to off so a plain `pytest` behaves exactly as it did before
    these existed; the point of the pair is to be able to run the same suite
    twice and compare, which `tools/bench_suite.py` does.
    """
    group = parser.getgroup("polyglot suite")
    group.addoption(
        "--persistent-workers",
        action="store_true",
        default=False,
        help="serve api.cli cases from one long-lived worker per backend "
        "instead of spawning an interpreter per case",
    )
    group.addoption(
        "--no-cache",
        action="store_true",
        default=False,
        help="bypass the test artifact cache; every build runs for real",
    )
    group.addoption(
        "--worker-verify",
        type=int,
        default=5,
        metavar="N",
        help="how many cases per worker are also run as a real spawn and "
        "compared before the worker is trusted (default: 5)",
    )


# Modules a new contributor can run on a machine with no Rust and no Zig
# install: the front end (lexing, parsing, AST, spans), type checking,
# ownership and borrow analysis, the diagnostics code table, the CLI floor,
# the include expander and the packaging contract. `pytest -m core_only` is
# documented in CONTRIBUTING.md as the pre-toolchain gate; the marker is
# applied here rather than in twenty-two files so the list stays in one place.
CORE_ONLY_MODULES = frozenset(
    {
        "test_r1_guard_optional_chain",
        "test_r1_trailing_enumerable",
        "test_r1_record_with_extension",
        "test_r1_units",
        "test_r1_did_you_mean",
        "test_python_lane_specials",
        "test_r2_computation_expressions",
        "test_antibug",
        "test_bug_index",
        "test_boundaries",
        "test_region_gc",
        "test_frontend_lexing",
        "test_frontend_parsing",
        "test_frontend_ast_utils",
        "test_frontend_spans",
        "test_parser_recovery",
        "test_edge_cases",
        "test_host_interpreter",
        "test_packaging_config",
        "test_std_include",
        "test_inline_lang",
        "test_termination_frame",
        "test_borrow_ergo",
        "test_generics",
        "test_m7_diagnostics",
        "test_diagnostic_contract",
        "test_cross_consistency",
        "test_tier2_borrow_regions",
        "test_tier2_container_construction",
        "test_tier2_traits",
        "test_tier2_memory_model",
        "test_tier2_drop_order",
        "test_tier2_control_flow_borrows",
        "test_tier3_batch_a",
        "test_tier3_batch_b",
        "test_tier3_batch_c",
        "test_tier3_collections_and_patterns",
        "test_tier3_async_frame",
        "test_tier3_async_drivers",
        "test_tier3_deref",
        "test_tier3_test_worker",
        "test_tier1_option_result_map",
        "test_types_rollout",
        "test_ownership_drop",
        "test_move_parity",
        "test_known_limitations",
        "test_pillar_feature_gates",
        "test_diagnostics_rollout",
        "test_f1_cli",
    }
)

# Native modules allowed to stay in the fast lane. One module is enough: it
# exercises `compile_sources`, the emit path and the load path end to end, so a
# regression in the lowerer fails the inner loop. Everything else native is
# demoted to `slow` (see `pytest_collection_modifyitems`).
NATIVE_FAST_CANARY = frozenset({"test_native_skeleton"})

# Modules that shell out to `zig` or `wasmtime`. They are toolchain tests, not
# language tests: the fast lane is Python-only, and CI installs the toolchains
# for the slow lane.
TOOLCHAIN_SLOW_MODULES = frozenset(
    {
        "test_zig_backend",
        "test_zig_rollout",
        "test_zig_special",
        "test_wasm_backend",
        "test_wasm_framework",
    }
)


def pytest_configure(config):
    # The test artifact cache and the worker pool are both opt-in plumbing that
    # has to exist before the first test runs, so they are set up here rather
    # than in a fixture: `pytest_configure` runs in every xdist worker too, and
    # each worker gets its own counters.
    from tools.test_artifacts import DEFAULT_CACHE_DIR, ENV_CACHE_DIR, ENV_NO_CACHE

    # The directory is set even under --no-cache: without it there is nowhere
    # for the per-process counters to land, and a bypassed lookup would go
    # unreported instead of showing up as `N bypassed` in the summary.
    os.environ.setdefault(ENV_CACHE_DIR, str(DEFAULT_CACHE_DIR))
    if config.getoption("no_cache"):
        os.environ[ENV_NO_CACHE] = "1"
    if config.getoption("persistent_workers"):
        os.environ["POLYGLOT_WORKER_VERIFY"] = str(config.getoption("worker_verify"))
        from tools.test_workers import install

        install()

    # Counters live in the process that did the work, and under xdist that is a
    # worker, not the controller. Each process drops a file at session end and
    # the controller sums them, so a run's hit rate is inspectable afterwards
    # instead of being a number only the (empty) controller ever saw.
    metrics_dir = Path(os.environ[ENV_CACHE_DIR]) / "metrics"
    if not os.environ.get("PYTEST_XDIST_WORKER"):
        shutil.rmtree(metrics_dir, ignore_errors=True)

    # --basetemp points inside build/, so the test trees sit next to the work
    # that produced them. pytest creates the leaf directory but not its parent,
    # so a bare `pytest` on a fresh clone would fail with FileNotFoundError.
    basetemp = getattr(config.option, "basetemp", None)
    if basetemp:
        directory = Path(basetemp)
        directory.parent.mkdir(parents=True, exist_ok=True)
        # A previous run leaves the xdist worker directories behind, and pytest
        # then raises FileExistsError before the session starts. Clear the
        # leftovers once, in the controller only: an xdist worker runs the same
        # hook and would otherwise wipe a sibling's files. `workerinput` is not
        # wired yet when this hook runs, so the worker is identified by the
        # environment variable xdist sets before it starts.
        worker = os.environ.get("PYTEST_XDIST_WORKER")
        cache_root = directory.parent / f"{directory.name}-cache"
        if not worker:
            if directory.is_dir():
                for child in directory.iterdir():
                    if child.is_dir():
                        shutil.rmtree(child, ignore_errors=True)
                    else:
                        child.unlink(missing_ok=True)
            # Worker caches are content-addressed too, but a run interrupted
            # mid-build can leave a stale manifest/object pair behind. Clear
            # the whole sibling cache tree once in the controller.
            shutil.rmtree(cache_root, ignore_errors=True)

    # The native backend keeps built extensions under $POLYGLOT_CACHE_DIR,
    # which `make` points at build/cache so `make clean-all` clears it. Every
    # xdist worker in one session shares that directory, and two workers
    # building the same source hash race on the same folder: one can read a
    # half-written manifest, and a clean case turns into an intermittent
    # mismatch. Give each worker its own cache and clear the tree once, in the
    # controller, so a run never inherits the previous one's artefacts.
    if basetemp:
        # The cache root is a sibling of the worker's basetemp, never inside it:
        # pytest creates `build/pytest-tmp/popen-gwN` itself with
        # `exist_ok=False`, so a cache directory built with `parents=True` under
        # that name makes the worker's first `tmp_path` request fail with
        # FileExistsError. Keeping the cache beside it removes the race.
        directory = Path(basetemp)
        if worker:
            # A worker's basetemp is <session-basetemp>/<worker-id>. Keep every
            # worker cache beside the session basetemp, never inside it, so a
            # later cleanup of the session tree cannot tear down a live build.
            session_base = directory.parent
            cache_base = session_base.parent / f"{session_base.name}-cache"
            os.environ["POLYGLOT_CACHE_DIR"] = str(cache_base / worker)

    config.addinivalue_line("markers", "native: requires cargo on PATH")
    config.addinivalue_line(
        "markers",
        "core_only: front-end, analysis and diagnostics tests that need no "
        "Rust or Zig toolchain",
    )
    config.addinivalue_line(
        "markers",
        "jit: needs the macOS Apple Silicon JIT backend",
    )
    config.addinivalue_line(
        "markers",
        "integration: needs checkouts outside this repository",
    )


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(config, items):
    """Merge all SOURCES from test modules, compile once, store namespace."""
    global _NATIVE_NS

    # The JIT tests already skip themselves on non-Apple-Silicon hosts. Tag
    # them here as well so `-m "not jit"` can keep platform-only tests out of
    # the default count, while a dedicated macOS job runs `-m jit` and asserts
    # that the host really supports the backend.
    for item in items:
        for mark in item.iter_markers("skipif"):
            reason = str(mark.kwargs.get("reason", ""))
            if not reason and len(mark.args) > 1:
                reason = str(mark.args[1])
            if "JIT" in reason or "Apple Silicon" in reason:
                item.add_marker(pytest.mark.jit)
                break

    for item in items:
        module = getattr(item, "module", None)
        if module is None:
            continue
        if module.__name__.rsplit(".", 1)[-1] not in CORE_ONLY_MODULES:
            continue
        # core_only promises "no Rust and no Zig toolchain". A test that needs
        # one of them carries `slow` or `native`, and must stay out: `-m
        # core_only` replaces the default `-m`, so marking it core_only would
        # drag a cargo build into the no-toolchain gate and fail outright on a
        # machine that has no cargo.
        if "slow" in item.keywords or "native" in item.keywords:
            continue
        item.add_marker(pytest.mark.core_only)

    # Demote every native test to `slow` except the toolchain canary. A native
    # item costs a cargo build, so it belongs in the slow lane; the canary keeps
    # one end-to-end compile in the fast lane so a broken lowerer is still
    # caught in the inner loop instead of only on the nightly run. `tryfirst`
    # matters: the `-m` filter runs in its own hook implementation, and the
    # deselection only sees markers that exist before that hook runs.
    for item in items:
        if "native" not in item.keywords:
            continue
        module = getattr(item, "module", None)
        name = "" if module is None else module.__name__.rsplit(".", 1)[-1]
        if name in NATIVE_FAST_CANARY:
            continue
        item.add_marker(pytest.mark.slow)

    for item in items:
        module = getattr(item, "module", None)
        if module is None:
            continue
        if module.__name__.rsplit(".", 1)[-1] in TOOLCHAIN_SLOW_MODULES:
            item.add_marker(pytest.mark.slow)

    if CARGO is None:
        for item in items:
            if "native" in item.keywords:
                item.add_marker(pytest.mark.skip(reason="cargo not found"))
        return

    # Collect unique modules (items may share a module) that can still select
    # the `native_ns` fixture. Compiling the merged sources costs seconds per
    # xdist worker; in the default fast lane those tests are all `slow` and
    # already deselected, so there is no namespace to build.
    markexpr = str(config.getoption("markexpr") or "")
    fast_lane = "not slow" in markexpr
    seen_modules: dict[str, Any] = {}
    for item in items:
        module = getattr(item, "module", None)
        if module is None:
            continue
        if "native_ns" not in getattr(item, "fixturenames", ()):
            continue
        if fast_lane and "slow" in item.keywords:
            continue
        seen_modules[module.__name__] = module

    sources = collect_from_modules(list(seen_modules.values()))
    if not sources:
        return

    _NATIVE_NS = compile_sources(sources)


@pytest.fixture(scope="session")
def native_ns() -> dict[str, Any]:
    """Return the compiled namespace containing all native test functions."""
    if _NATIVE_NS is None:
        pytest.skip("native namespace not built (no SOURCES found)")
    return _NATIVE_NS


@pytest.fixture(scope="session")
def native_backend():
    """Raw NativeBackend instance for tests that need full control."""
    if CARGO is None:
        pytest.skip("cargo not found on PATH")
    from backends import get_backend

    return get_backend("native", trusted=True)


def pytest_sessionfinish(session, exitstatus):
    """Leave this process's counters where the controller can total them."""
    from tools.test_artifacts import dump_metrics as dump_cache
    from tools.test_workers import dump_metrics as dump_workers

    root = os.environ.get("POLYGLOT_TEST_CACHE_DIR")
    if not root:
        return
    directory = Path(root) / "metrics"
    pid = os.getpid()
    dump_cache(directory / f"cache-metrics-{pid}.json")
    dump_workers(directory / f"metrics-{pid}.json")


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    """Report what the cache and the workers actually did.

    The totals come from the per-process files rather than from this process's
    own counters: under xdist the work happens in the workers, and reading a
    controller-only counter would print a row of zeros for a run that used the
    switches heavily. Printed only when something happened, always as counts.
    """
    from tools.test_artifacts import collect_metrics as collect_cache
    from tools.test_workers import collect_metrics as collect_workers

    root = os.environ.get("POLYGLOT_TEST_CACHE_DIR")
    directory = Path(root) / "metrics" if root else Path("build") / "metrics"
    cache = collect_cache(directory)
    workers = collect_workers(directory)
    if not (cache["hits"] or cache["misses"] or cache["bypassed"] or workers["requests"]):
        return

    terminalreporter.write_sep("-", "polyglot suite: cache and workers")
    terminalreporter.write_line(
        "artifact cache: "
        f"{cache['hits']:.0f} hit, {cache['misses']:.0f} miss, "
        f"{cache['failures']:.0f} failed, {cache['bypassed']:.0f} bypassed "
        f"(hit rate {cache['hit_rate']:.1%}); "
        f"build {cache['build_ms'] / 1000:.1f}s, reuse {cache['hit_ms'] / 1000:.2f}s"
    )
    terminalreporter.write_line(
        "workers: "
        f"{workers['requests']} request, {workers['served']} served, "
        f"{workers['spawned']} spawned, {workers['reuse']} reused, "
        f"{workers['restarted']} restarted, {workers['fallbacks']} fell back, "
        f"{workers['verified']} verified, {workers['mismatches']} mismatch "
        f"({workers['processes']} counter files)"
    )


def pytest_unconfigure(config):
    """Stop the workers; leave the environment as it was found."""
    if config.getoption("persistent_workers"):
        from tools.test_workers import uninstall

        uninstall()
