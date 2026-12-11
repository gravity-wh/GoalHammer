"""Sky130HD PDK plugin."""

from typing import Dict, List

from goalhammer.plugins.pdks.base import BasePdkPlugin
from goalhammer.schemas.pdk import TechSpec


class Sky130HdPdkPlugin(BasePdkPlugin):
    def get_tech_spec(self) -> TechSpec:
        return TechSpec(
            pdk_name="sky130hd",
            time_unit_to_ns=1.0,
            area_unit_to_um2=1.0,
            power_unit_to_mw=1.0,
            dont_use_cells=["sky130_fd_sc_hd__probe_p_8", "sky130_fd_sc_hd__probec_p_8"],
            tunable_bounds={
                "core_utilization": (0.2, 0.80),
                "place_density": (0.3, 0.85),
                "clock_period_ns": (2.0, 100.0),
            },
        )

    def get_library_files(self, corner: str = "typical") -> Dict[str, List[str]]:
        return {
            "lib": [f"sky130hd/lib/sky130_fd_sc_hd__{corner}.lib"],
            "lef": ["sky130hd/lef/sky130_fd_sc_hd_merged.lef"],
            "gds": ["sky130hd/gds/sky130_fd_sc_hd.gds"],
        }
