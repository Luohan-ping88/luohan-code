"""五类主张的判据实现（每类一个模块，互不共享"显著性"口径）。"""

from __future__ import annotations

from . import decision, engineering, prediction, structural, theory

__all__ = ["decision", "engineering", "prediction", "structural", "theory"]
