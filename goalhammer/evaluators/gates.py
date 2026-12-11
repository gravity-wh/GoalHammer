"""BaseGate and GateResult contracts for Depth 0-4 deterministic gates."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List

from goalhammer.configs.resolver import ResolvedIR
from goalhammer.schemas.pack import ProjectPackSpec
from goalhammer.schemas.pdk import TechSpec
from goalhammer.schemas.state import EvalDepth, StatusCode


@dataclass(frozen=True)
class GateResult:
    """Deterministic output of a single BaseGate evaluation."""

    passed: bool
    status_code: StatusCode
    raw_log: str = ""
    metrics: Dict[str, Any] = field(default_factory=dict)
    bottleneck_hints: List[str] = field(default_factory=list)


class BaseGate(ABC):
    """Abstract base class for Depth 0..4 deterministic evaluator gates."""

    depth: EvalDepth

    @abstractmethod
    def evaluate(
        self,
        worktree_path: str,
        pack: ProjectPackSpec,
        pdk: TechSpec,
        resolved_cfg: ResolvedIR,
    ) -> GateResult:
        """Execute single-level deterministic gate without raising raw tool exceptions."""
