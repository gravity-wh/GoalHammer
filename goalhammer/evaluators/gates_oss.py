"""Concrete Depth 0-4 open-source EDA evaluator gates."""

from __future__ import annotations

from pathlib import Path
from typing import Dict

from goalhammer.configs.resolver import ResolvedIR
from goalhammer.evaluators.gates import BaseGate, GateResult
from goalhammer.exceptions import ToolUnavailableError
from goalhammer.plugins.tools.base import BaseToolPlugin
from goalhammer.plugins.tools.openroad import OpenRoadPlugin
from goalhammer.plugins.tools.symbiyosys import SymbiYosysPlugin
from goalhammer.plugins.tools.verilator import VerilatorPlugin
from goalhammer.plugins.tools.yosys import YosysPlugin
from goalhammer.schemas.pack import ProjectPackSpec
from goalhammer.schemas.pdk import TechSpec
from goalhammer.schemas.state import EvalDepth, StatusCode


class _ToolBackedGate(BaseGate):
    """Shared helper for gates backed by a BaseToolPlugin."""

    fail_status: StatusCode

    def __init__(self, plugin: BaseToolPlugin, timeout_sec: int = 120) -> None:
        self.plugin = plugin
        self.timeout_sec = timeout_sec

    def _run_plugin(
        self,
        worktree_path: str,
        pack: ProjectPackSpec,
        pdk: TechSpec,
        resolved_cfg: ResolvedIR,
    ) -> GateResult:
        params = {
            "top_module": pack.top_module,
            "rtl_files": pack.rtl_files,
            **resolved_cfg.data,
        }
        try:
            self.plugin.validate_params(params, pdk)
            script_path = self.plugin.render_script(params, pdk, worktree_path)
            raw = self.plugin.execute(script_path, timeout_sec=self.timeout_sec)
        except ToolUnavailableError as exc:
            return GateResult(
                passed=False,
                status_code=self.fail_status,
                raw_log=str(exc),
                metrics={"tool_unavailable": True},
            )

        if raw.timed_out:
            return GateResult(
                passed=False,
                status_code=StatusCode.ERR_TIMEOUT,
                raw_log=raw.stderr or raw.stdout,
            )

        metrics = self.plugin.parse_metrics(raw, pdk)
        passed = raw.returncode == 0
        return GateResult(
            passed=passed,
            status_code=StatusCode.PASS_SHALLOW if passed else self.fail_status,
            raw_log=raw.stdout + "\n" + raw.stderr,
            metrics=metrics,
        )


class VerilatorLintGate(_ToolBackedGate):
    depth = EvalDepth.DEPTH_0_LINT_IFACE
    fail_status = StatusCode.ERR_SYNTAX

    def __init__(self, timeout_sec: int = 60) -> None:
        super().__init__(VerilatorPlugin(), timeout_sec=timeout_sec)

    def evaluate(
        self, worktree_path: str, pack: ProjectPackSpec, pdk: TechSpec, resolved_cfg: ResolvedIR
    ) -> GateResult:
        return self._run_plugin(worktree_path, pack, pdk, resolved_cfg)


class CocotbSimGate(_ToolBackedGate):
    depth = EvalDepth.DEPTH_1_FUNC_SIM
    fail_status = StatusCode.ERR_FUNC_FAIL

    def __init__(self, timeout_sec: int = 120) -> None:
        super().__init__(VerilatorPlugin(), timeout_sec=timeout_sec)

    def evaluate(
        self, worktree_path: str, pack: ProjectPackSpec, pdk: TechSpec, resolved_cfg: ResolvedIR
    ) -> GateResult:
        hidden_tb = Path(worktree_path) / pack.hidden_test_entrypoint
        if not hidden_tb.exists():
            return GateResult(
                passed=False,
                status_code=StatusCode.ERR_FUNC_FAIL,
                raw_log=f"Missing hidden test entrypoint: {hidden_tb}",
            )
        return self._run_plugin(worktree_path, pack, pdk, resolved_cfg)


class SymbiYosysEquivGate(_ToolBackedGate):
    depth = EvalDepth.DEPTH_2_FORMAL_EQ
    fail_status = StatusCode.ERR_EQUIV_VIOLATION

    def __init__(self, timeout_sec: int = 180) -> None:
        super().__init__(SymbiYosysPlugin(), timeout_sec=timeout_sec)

    def evaluate(
        self, worktree_path: str, pack: ProjectPackSpec, pdk: TechSpec, resolved_cfg: ResolvedIR
    ) -> GateResult:
        return self._run_plugin(worktree_path, pack, pdk, resolved_cfg)


class YosysShallowSynGate(_ToolBackedGate):
    depth = EvalDepth.DEPTH_3_SHALLOW_SYN
    fail_status = StatusCode.ERR_SYNTAX

    def __init__(self, timeout_sec: int = 180) -> None:
        super().__init__(YosysPlugin(), timeout_sec=timeout_sec)

    def evaluate(
        self, worktree_path: str, pack: ProjectPackSpec, pdk: TechSpec, resolved_cfg: ResolvedIR
    ) -> GateResult:
        return self._run_plugin(worktree_path, pack, pdk, resolved_cfg)


class OpenRoadParStaGate(_ToolBackedGate):
    depth = EvalDepth.DEPTH_4_DEEP_PAR_STA
    fail_status = StatusCode.ERR_BACKEND_DRC

    def __init__(self, timeout_sec: int = 300) -> None:
        super().__init__(OpenRoadPlugin(), timeout_sec=timeout_sec)

    def evaluate(
        self, worktree_path: str, pack: ProjectPackSpec, pdk: TechSpec, resolved_cfg: ResolvedIR
    ) -> GateResult:
        res = self._run_plugin(worktree_path, pack, pdk, resolved_cfg)
        if res.passed:
            return GateResult(
                passed=True,
                status_code=StatusCode.PASS_DEEP,
                raw_log=res.raw_log,
                metrics=res.metrics,
            )
        return res


def build_default_oss_gates() -> Dict[EvalDepth, BaseGate]:
    """Return standard Depth 0-4 open-source gate mapping."""
    return {
        EvalDepth.DEPTH_0_LINT_IFACE: VerilatorLintGate(),
        EvalDepth.DEPTH_1_FUNC_SIM: CocotbSimGate(),
        EvalDepth.DEPTH_2_FORMAL_EQ: SymbiYosysEquivGate(),
        EvalDepth.DEPTH_3_SHALLOW_SYN: YosysShallowSynGate(),
        EvalDepth.DEPTH_4_DEEP_PAR_STA: OpenRoadParStaGate(),
    }
