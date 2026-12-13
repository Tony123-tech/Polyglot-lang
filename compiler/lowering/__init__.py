"""The shared lowering layer.

Phase 0-3 observed each backend's own desugaring; this package is the layer
itself.  See :mod:`compiler.lowering.ir` for the node contract and
:mod:`compiler.lowering.driver` for the pipeline entry points.
"""

from compiler.lowering.driver import (
    LANE_CLASSES,
    capabilities,
    emit,
    gaps,
    lane,
    lower_source,
    lower_text,
    try_emit,
)

__all__ = [
    "LANE_CLASSES",
    "capabilities",
    "emit",
    "gaps",
    "lane",
    "lower_source",
    "lower_text",
    "try_emit",
]
