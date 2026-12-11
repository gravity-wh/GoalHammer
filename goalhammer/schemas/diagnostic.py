"""Diagnostic payload, bottleneck items, and delta metrics contracts."""

from typing import List, Optional
from pydantic import BaseModel, Field

from goalhammer.schemas.state import EvalDepth, ParetoRelation, StateId, StatusCode


class BottleneckItem(BaseModel, frozen=True):
    module: str
    signal_or_path: str
    line_range: Optional[tuple[int, int]] = None
    metric_name: str
    severity_value: float
    summary: str = Field(max_length=240)


class DeltaMetrics(BaseModel, frozen=True):
    area_um2: Optional[float] = None
    wns_ns: Optional[float] = None
    tns_ns: Optional[float] = None
    power_mw: Optional[float] = None
    hpwl_um: Optional[float] = None
    logic_depth: Optional[int] = None
    delta_area_pct: Optional[float] = None
    delta_wns_ns: Optional[float] = None
    delta_power_pct: Optional[float] = None
    fom: Optional[float] = None
    ppa_geomean: Optional[float] = None
    pareto_relation: ParetoRelation = ParetoRelation.INELIGIBLE


class DiagnosticPayload(BaseModel, frozen=True):
    status_code: StatusCode
    max_depth_reached: EvalDepth
    duration_sec: float
    delta_metrics: DeltaMetrics
    bottleneck_map: List[BottleneckItem] = Field(default_factory=list, max_length=5)
    suggested_transition: Optional[StateId] = None
    compressed_summary: str = Field(max_length=600)
