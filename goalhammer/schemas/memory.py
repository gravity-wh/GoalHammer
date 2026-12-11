"""Trajectory, skill, and avoid-memory contracts."""

from enum import Enum
from typing import List, Literal, Optional
from pydantic import BaseModel, Field

from goalhammer.schemas.diagnostic import DiagnosticPayload
from goalhammer.schemas.state import StateId


class SkillConfidence(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    AVOID = "AVOID"


class TrajectoryStep(BaseModel, frozen=True):
    step_index: int
    parent_commit: str
    candidate_commit: Optional[str] = None
    state_before: StateId
    state_after: StateId
    action_diff_summary: str = Field(max_length=800)
    diagnostic: DiagnosticPayload
    outcome_label: Literal["POSITIVE_COMMIT", "NEGATIVE_ROLLBACK"]
    cost_usd: float
    applied_skill_ids: List[str] = Field(default_factory=list)


class ApplicabilityCondition(BaseModel, frozen=True):
    bottleneck_metrics: List[str]
    pdk_names: List[str] = Field(default_factory=list)
    min_severity: Optional[float] = None
    required_context_keywords: List[str] = Field(default_factory=list)


class PatternStrategySkill(BaseModel, frozen=True):
    skill_id: str
    pattern_name: str
    applicability: ApplicabilityCondition
    strategy_summary: str = Field(max_length=320)
    avoid_reason: Optional[str] = Field(default=None, max_length=240)
    confidence: SkillConfidence
    avoid_flag: bool = False
    empirical_fom_delta_pct: Optional[float] = None
    sec_pass_count: int = 0
    failure_count: int = 0
    origin_pack_id: str
