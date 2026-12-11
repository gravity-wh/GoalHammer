"""Nangate45 PDK plugin."""

from typing import Dict, List

from goalhammer.plugins.pdks.base import BasePdkPlugin
from goalhammer.schemas.pdk import TechSpec


class Nangate45PdkPlugin(BasePdkPlugin):
    def get_tech_spec(self) -> TechSpec:
        return TechSpec(
            pdk_name="nangate45",
            time_unit_to_ns=1.0,
            area_unit_to_um2=1.0,
            power_unit_to_mw=1.0,
            dont_use_cells=["ANTENNA_X1", "FILLCELL_X1"],
            tunable_bounds={
                "core_utilization": (0.2, 0.85),
                "place_density": (0.3, 0.9),
                "clock_period_ns": (0.5, 50.0),
            },
        )

    def get_library_files(self, corner: str = "typical") -> Dict[str, List[str]]:
        return {
            "lib": [f"nangate45/lib/NangateOpenCellLibrary_{corner}.lib"],
            "lef": ["nangate45/lef/NangateOpenCellLibrary.macro.lef"],
            "gds": ["nangate45/gds/NangateOpenCellLibrary.gds"],
        }
