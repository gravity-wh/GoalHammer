"""OpenROAD PAR and OpenSTA timing plugin."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any, Dict

from goalhammer.plugins.pdks.base import UnitNormalizer
from goalhammer.plugins.tools.base import BaseToolPlugin, RawToolResult
from goalhammer.schemas.pdk import TechSpec


class OpenRoadPlugin(BaseToolPlugin):
    action_name = "par"
    tool_name = "openroad"

    def validate_params(self, params: Dict[str, Any], pdk: TechSpec) -> None:
        self._check_tunable_bounds(params, pdk)

    def render_script(self, params: Dict[str, Any], pdk: TechSpec, work_dir: str) -> str:
        tcl_path = Path(work_dir) / "run_openroad.tcl"
        util = params.get("core_utilization", 0.5)
        tcl_path.write_text(
            f"# OpenROAD flow for {pdk.pdk_name}\nset core_util {util}\nreport_wns\nreport_tns\n",
            encoding="utf-8",
        )
        return str(tcl_path)

    def execute(self, script_path: str, timeout_sec: int) -> RawToolResult:
        return self._run_binary(["openroad", "-exit", script_path], timeout_sec=timeout_sec)

    def parse_metrics(self, raw_result: RawToolResult, pdk: TechSpec) -> Dict[str, Any]:
        wns_m = re.search(r"wns\s+(-?[0-9.]+)", raw_result.stdout, re.IGNORECASE)
        tns_m = re.search(r"tns\s+(-?[0-9.]+)", raw_result.stdout, re.IGNORECASE)
        area_m = re.search(r"design_area\s+([0-9.]+)", raw_result.stdout, re.IGNORECASE)
        return {
            "wns_ns": UnitNormalizer.normalize_timing(float(wns_m.group(1)), pdk) if wns_m else None,
            "tns_ns": UnitNormalizer.normalize_timing(float(tns_m.group(1)), pdk) if tns_m else None,
            "area_um2": UnitNormalizer.normalize_area(float(area_m.group(1)), pdk) if area_m else None,
        }
