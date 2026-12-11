"""PDK technology specification contract."""

from typing import Dict, List, Literal
from pydantic import BaseModel, Field


class TechSpec(BaseModel, frozen=True):
    pdk_name: Literal["nangate45", "sky130hd", "asap7"]
    time_unit_to_ns: float
    area_unit_to_um2: float
    power_unit_to_mw: float
    pdk_root_env: str = "MCP_OPENROAD_PDK_ROOT"
    dont_use_cells: List[str] = Field(default_factory=list)
    tunable_bounds: Dict[str, tuple[float, float]] = Field(default_factory=dict)
