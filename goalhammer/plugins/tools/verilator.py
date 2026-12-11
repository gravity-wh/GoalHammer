"""Verilator lint and cocotb simulation plugin."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from goalhammer.plugins.tools.base import BaseToolPlugin, RawToolResult
from goalhammer.schemas.pdk import TechSpec


class VerilatorPlugin(BaseToolPlugin):
    action_name = "lint"
    tool_name = "verilator"

    def validate_params(self, params: Dict[str, Any], pdk: TechSpec) -> None:
        self._check_tunable_bounds(params, pdk)

    def render_script(self, params: Dict[str, Any], pdk: TechSpec, work_dir: str) -> str:
        top = params.get("top_module", "top")
        files = " ".join(params.get("rtl_files", []))
        script = Path(work_dir) / "run_verilator.sh"
        script.write_text(f"verilator --lint-only --top-module {top} {files}\n", encoding="utf-8")
        return str(script)

    def execute(self, script_path: str, timeout_sec: int) -> RawToolResult:
        return self._run_binary(["bash", script_path], timeout_sec=timeout_sec)

    def parse_metrics(self, raw_result: RawToolResult, pdk: TechSpec) -> Dict[str, Any]:
        return {
            "passed": raw_result.returncode == 0 and not raw_result.timed_out,
            "error_count": raw_result.stderr.count("%Error"),
            "warning_count": raw_result.stderr.count("%Warning"),
        }
