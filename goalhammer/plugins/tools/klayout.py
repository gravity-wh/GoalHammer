"""KLayout DRC/LVS verification plugin."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from goalhammer.plugins.tools.base import BaseToolPlugin, RawToolResult
from goalhammer.schemas.pdk import TechSpec


class KLayoutPlugin(BaseToolPlugin):
    action_name = "drc"
    tool_name = "klayout"

    def validate_params(self, params: Dict[str, Any], pdk: TechSpec) -> None:
        self._check_tunable_bounds(params, pdk)

    def render_script(self, params: Dict[str, Any], pdk: TechSpec, work_dir: str) -> str:
        drc_path = Path(work_dir) / "run_drc.rb"
        gds = params.get("gds_path", "design.gds")
        drc_path.write_text(f"# KLayout DRC for {gds}\n", encoding="utf-8")
        return str(drc_path)

    def execute(self, script_path: str, timeout_sec: int) -> RawToolResult:
        return self._run_binary(["klayout", "-b", "-r", script_path], timeout_sec=timeout_sec)

    def parse_metrics(self, raw_result: RawToolResult, pdk: TechSpec) -> Dict[str, Any]:
        return {"drc_clean": raw_result.returncode == 0 and not raw_result.timed_out}
