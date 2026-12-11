"""Goal configuration and invariant contracts."""

from typing import List, Literal, Optional
from pydantic import BaseModel, Field


class ObjectiveAxis(BaseModel, frozen=True):
    metric: Literal["area_um2", "wns_ns", "tns_ns", "power_mw", "fom"]
    direction: Literal["minimize", "maximize"]
    target_threshold: Optional[float] = None
    priority_weight: float = Field(default=1.0, ge=0.0)


class InvariantSpec(BaseModel, frozen=True):
    preserve_ports: bool = True
    preserve_latency_cycles: bool = True
    require_formal_equiv: bool = True
    max_numerical_error: Optional[float] = None


class GoalConfig(BaseModel, frozen=True):
    goal_id: str
    invariants: InvariantSpec
    objectives: List[ObjectiveAxis]
    shallow_promote_min_gain_pct: float = 2.0
    patience_threshold: int = 3
    max_repair_retries: int = 3
    wall_clock_limit_sec: int = 480
    max_turns: int = 40
    budget_limit_usd: float = 5.0
