"""Yosys synthesis and ABC logic optimization plugin."""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any, Dict

from goalhammer.plugins.tools.base import BaseToolPlugin, RawToolResult
from goalhammer.schemas.pdk import TechSpec


class YosysPlugin(BaseToolPlugin):
    action_name = "synthesis"
    tool_name = "yosys"

    def validate_params(self, params: Dict[str, Any], pdk: TechSpec) -> None:
        self._check_tunable_bounds(params, pdk)

    def render_script(self, params: Dict[str, Any], pdk: TechSpec, work_dir: str) -> str:
        top = params.get("top_module", "top")
        files = " ".join(params.get("rtl_files", []))
        ys_path = Path(work_dir) / "synth.ys"
        ys_path.write_text(
            f"read_verilog -sv {files}\nhierarchy -top {top}\nproc; opt; techmap; opt\nstat\n",
            encoding="utf-8",
        )
        return str(ys_path)

    def execute(self, script_path: str, timeout_sec: int) -> RawToolResult:
        return self._run_binary(["yosys", "-s", script_path], timeout_sec=timeout_sec)

    def parse_metrics(self, raw_result: RawToolResult, pdk: TechSpec) -> Dict[str, Any]:
        cells_match = re.search(r"Number of cells:\s+(\d+)", raw_result.stdout)
        area_match = re.search(r"Chip area for module.*?:\s+([0-9.]+)", raw_result.stdout)
        return {
            "cell_count": int(cells_match.group(1)) if cells_match else None,
            "area_um2": float(area_match.group(1)) * pdk.area_unit_to_um2 if area_match else None,
        }
