"""ParetoRegistry: non-dominated frontier tracking, FoM, and hypervolume delta."""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import List, Optional

from goalhammer.schemas.diagnostic import DeltaMetrics
from goalhammer.schemas.goal import GoalConfig
from goalhammer.schemas.state import ParetoRelation


@dataclass(frozen=True)
class ParetoEntry:
    commit_hash: str
    metrics: DeltaMetrics


class ParetoRegistry:
    """Track non-dominated PPA frontier and compute dominance / hypervolume."""

    def __init__(self, goal: GoalConfig) -> None:
        self.goal = goal
        self._frontier: List[ParetoEntry] = []
        self._hv_history: List[float] = []

    @property
    def frontier(self) -> List[ParetoEntry]:
        return list(self._frontier)

    def evaluate_candidate(
        self, metrics: DeltaMetrics, commit_hash: str = ""
    ) -> ParetoRelation:
        """Determine Pareto relation of candidate against current frontier and update if non-dominated."""
        if not self._frontier:
            if commit_hash:
                self._frontier.append(ParetoEntry(commit_hash=commit_hash, metrics=metrics))
                self._hv_history.append(self._approx_hypervolume())
            return ParetoRelation.DOMINATES

        dominates_any = False
        for entry in self._frontier:
            if self._dominates(entry.metrics, metrics):
                return ParetoRelation.DOMINATED
            if self._dominates(metrics, entry.metrics):
                dominates_any = True

        if commit_hash:
            self._frontier = [
                e for e in self._frontier if not self._dominates(metrics, e.metrics)
            ]
            self._frontier.append(ParetoEntry(commit_hash=commit_hash, metrics=metrics))
            self._hv_history.append(self._approx_hypervolume())

        return ParetoRelation.DOMINATES if dominates_any else ParetoRelation.NON_DOMINATED

    def compute_hypervolume_delta(self) -> float:
        """Return hypervolume improvement over the last step."""
        if len(self._hv_history) < 2:
            return self._hv_history[-1] if self._hv_history else 0.0
        return self._hv_history[-1] - self._hv_history[-2]

    @staticmethod
    def compute_ppa_geomean(
        area_ratio: Optional[float],
        wns_ratio: Optional[float],
        power_ratio: Optional[float],
    ) -> Optional[float]:
        vals = [v for v in (area_ratio, wns_ratio, power_ratio) if v is not None and v > 0]
        if not vals:
            return None
        return math.prod(vals) ** (1.0 / len(vals))

    def _dominates(self, a: DeltaMetrics, b: DeltaMetrics) -> bool:
        better_in_one = False
        for axis in self.goal.objectives:
            va = getattr(a, axis.metric, None)
            vb = getattr(b, axis.metric, None)
            if va is None or vb is None:
                continue
            if axis.direction == "minimize":
                if va > vb:
                    return False
                if va < vb:
                    better_in_one = True
            else:
                if va < vb:
                    return False
                if va > vb:
                    better_in_one = True
        return better_in_one

    def _approx_hypervolume(self) -> float:
        if not self._frontier:
            return 0.0
        total = 0.0
        for entry in self._frontier:
            score = 0.0
            for axis in self.goal.objectives:
                val = getattr(entry.metrics, axis.metric, None)
                if val is None:
                    continue
                score += (-val if axis.direction == "minimize" else val) * axis.priority_weight
            total += score
        return total
