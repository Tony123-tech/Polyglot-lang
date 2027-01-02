"""Minimal outcome classifier for differential fuzzing.

Separates:
  * refused_by_front_end  — E001–E008 diagnostics the checker reports
  * reference_divergence  — exit code, stdout/stderr, panic message mismatch
  * agree                 — both lanes agree (no finding)
"""

from __future__ import annotations

import re

_E_CODE_RE = re.compile(r"E\d{3}")

from dataclasses import dataclass
from typing import Any


@dataclass
class Verdict:
    """Outcome of running one program through one lane vs the reference."""

    status: str  # one of: agree, refused_by_front_end, reference_divergence
    kind: str | None = None  # e.g. "E003", "lane_hang", "value_mismatch"
    detail: str = ""  # human-readable description
    value: int | None = None  # returned value from main(), if any


def classify(
    lane_result: dict[str, Any],
    reference_result: dict[str, Any],
) -> Verdict:
    """Classify the disagreement between one lane and the reference.

    Parameters
    ----------
    lane_result: dict from the lane's ``run`` or ``check`` invocation.
    reference_result: dict from the reference backend's ``run`` or ``check``.

    Returns
    -------
    Verdict with ``status`` set to one of:

    * ``"agree"`` — both sides produced the same result.
    * ``"refused_by_front_end"`` — the lane (or reference) refused first
      with a known diagnostic code E001–E008.
    * ``"reference_divergence"`` — the reference refused or produced a
      different result the lane did not.
    """
    lane_status = lane_result.get("status", "")
    ref_status = reference_result.get("status", "")

    # Both agreed on something or both refused → agreement
    if lane_status == ref_status:
        return Verdict(status="agree", detail="both " + lane_status)

    # Check the detail field for E-nnn codes (front-end diagnostics)
    lane_detail_has_diag = _has_diagnostic_code(lane_result.get("detail", ""))
    ref_detail_has_diag = _has_diagnostic_code(reference_result.get("detail", ""))

    # Lane refused first with a diagnostic code E001–E008
    if lane_detail_has_diag and not ref_detail_has_diag:
        return Verdict(
            status="refused_by_front_end",
            kind=_extract_diagnostic_code(lane_result.get("detail", "")),
            detail="lane refused with front-end diagnostic "
            + lane_result.get("detail", ""),
        )

    # Reference refused first with a diagnostic code E001–E008
    if ref_detail_has_diag and not lane_detail_has_diag:
        return Verdict(
            status="reference_divergence",
            kind=_extract_diagnostic_code(reference_result.get("detail", "")),
            detail="reference refused with front-end diagnostic "
            + reference_result.get("detail", ""),
        )

    # One side raised, the other returned → divergence
    lane_raised = lane_result.get("error_type") is not None
    ref_raised = reference_result.get("error_type") is not None

    if lane_raised and not ref_raised:
        return Verdict(
            status="reference_divergence",
            kind="runtime_crash",
            detail="lane crashed; reference returned " + str(lane_result.get("value")),
        )

    if ref_raised and not lane_raised:
        return Verdict(
            status="reference_divergence",
            kind="runtime_crash",
            detail="reference crashed; lane returned " + str(lane_result.get("value")),
        )

    # Both raised with different exception classes → divergence
    if lane_raised and ref_raised:
        lane_class = lane_result.get("error_type", "")
        ref_class = reference_result.get("error_type", "")
        if lane_class != ref_class:
            return Verdict(
                status="reference_divergence",
                kind="panic_mismatch",
                detail="exception classes differ: lane="
                + lane_class
                + " ref="
                + ref_class,
            )
        # Same class but different messages → still a mismatch
        lane_msg = lane_result.get("detail", "")
        ref_msg = reference_result.get("detail", "")
        if lane_msg != ref_msg:
            return Verdict(
                status="reference_divergence",
                kind="panic_mismatch",
                detail="same exception class, different messages",
            )

    # Fallback: compare stdout / return value
    lane_stdout = lane_result.get("stdout", "")
    ref_stdout = reference_result.get("stdout", "")
    lane_value = lane_result.get("value")
    ref_value = reference_result.get("value")

    if lane_stdout != ref_stdout or lane_value != ref_value:
        return Verdict(
            status="reference_divergence",
            kind="value_mismatch",
            detail="stdout or return value differs",
        )

    # Everything else → agreement
    return Verdict(status="agree")


def _has_diagnostic_code(detail: str) -> bool:
    """True when *detail* contains an E-nnn diagnostic code."""
    # Look for ``E"" followed by exactly 3 digits
    return bool(_E_CODE_RE.search(detail))


def _extract_diagnostic_code(detail: str) -> str | None:
    r"""Return the first ``E""\d{3}`` found in *detail*, or None."""
    m = _E_CODE_RE.search(detail)
    return m.group(0) if m else None
