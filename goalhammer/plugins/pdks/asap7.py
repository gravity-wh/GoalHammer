"""ASAP7 PDK plugin (native picosecond timing)."""

from typing import Dict, List

from goalhammer.plugins.pdks.base import BasePdkPlugin
from goalhammer.schemas.pdk import TechSpec


class Asap7PdkPlugin(BasePdkPlugin):
    def get_tech_spec(self) -> TechSpec:
        return TechSpec(
            pdk_name="asap7",
            time_unit_to_ns=0.001,
            area_unit_to_um2=1.0,
            power_unit_to_mw=1.0,
            dont_use_cells=["ICG*", "TIEHI*", "TIELO*"],
            tunable_bounds={
                "core_utilization": (0.25, 0.85),
                "place_density": (0.35, 0.90),
                "clock_period_ns": (0.2, 20.0),
            },
        )

    def get_library_files(self, corner: str = "typical") -> Dict[str, List[str]]:
        return {
            "lib": [f"asap7/lib/asap7sc7p5t_{corner}.lib"],
            "lef": ["asap7/lef/asap7sc7p5t_28_R_4x_220121a.lef"],
            "gds": ["asap7/gds/asap7sc7p5t_28_R_220121a.gds"],
        }
