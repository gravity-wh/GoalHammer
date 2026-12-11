"""SymbiYosys / eqy formal equivalence plugin."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from goalhammer.plugins.tools.base import BaseToolPlugin, RawToolResult
from goalhammer.schemas.pdk import TechSpec


class SymbiYosysPlugin(BaseToolPlugin):
    action_name = "formal"
    tool_name = "sby"

    def validate_params(self, params: Dict[str, Any], pdk: TechSpec) -> None:
        self._check_tunable_bounds(params, pdk)

    def render_script(self, params: Dict[str, Any], pdk: TechSpec, work_dir: str) -> str:
        sby_path = Path(work_dir) / "equiv.sby"
        depth = int(params.get("bmc_depth", 20))
        sby_path.write_text(
            f"[options]\nmode bmc\ndepth {depth}\n\n[engines]\nsmtbmc z3\n",
            encoding="utf-8",
        )
        return str(sby_path)

    def execute(self, script_path: str, timeout_sec: int) -> RawToolResult:
        return self._run_binary(["sby", "-f", script_path], timeout_sec=timeout_sec)

    def parse_metrics(self, raw_result: RawToolResult, pdk: TechSpec) -> Dict[str, Any]:
        passed = raw_result.returncode == 0 and "PASS" in raw_result.stdout
        return {"equiv_passed": passed, "timed_out": raw_result.timed_out}
