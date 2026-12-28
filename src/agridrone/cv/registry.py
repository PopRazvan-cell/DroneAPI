"""Analyzer registry (contracts §6)."""

from __future__ import annotations

import importlib
from typing import Any

from agridrone.core.errors import NotFoundError
from agridrone.cv.common.base import AnalysisType, Analyzer

_REGISTRY: dict[tuple[AnalysisType, str], tuple[str, str]] = {
    (AnalysisType.WATER, "baseline"): ("agridrone.cv.water.baseline", "WaterBaselineAnalyzer"),
    (AnalysisType.GAPS, "baseline"): ("agridrone.cv.gaps.analyzer", "GapsBaselineAnalyzer"),
}


def register_analyzer(
    analysis_type: AnalysisType,
    name: str,
    module: str,
    class_name: str,
) -> None:
    """Register an analyzer implementation by type and short name."""
    _REGISTRY[(analysis_type, name)] = (module, class_name)


def get_analyzer(analysis_type: AnalysisType | str, name: str = "baseline") -> Analyzer:
    """Return a fresh analyzer instance for a type and implementation name."""
    resolved_type = AnalysisType(analysis_type)
    try:
        module_name, class_name = _REGISTRY[(resolved_type, name)]
    except KeyError as exc:
        available = ", ".join(n for t, n in _REGISTRY if t == resolved_type)
        raise NotFoundError(
            f"Unknown analyzer {resolved_type.value}/{name}; available: {available or 'none'}"
        ) from exc
    module = importlib.import_module(module_name)
    analyzer_class: Any = getattr(module, class_name)
    analyzer: Analyzer = analyzer_class()
    return analyzer
