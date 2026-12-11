"""HardEvaluatorPipeline: short-circuit Depth 0..4 evaluation pipeline."""

from __future__ import annotations

import time
from typing import Dict, List

from goalhammer.configs.resolver import ResolvedIR
from goalhammer.evaluators.compressor import LogCompressor
from goalhammer.evaluators.gates import BaseGate
from goalhammer.evaluators.pareto import ParetoRegistry
from goalhammer.schemas.diagnostic import DeltaMetrics, DiagnosticPayload
from goalhammer.schemas.pack import ProjectPackSpec
from goalhammer.schemas.pdk import TechSpec
from goalhammer.schemas.state import EvalDepth, ParetoRelation, StateId, StatusCode


class HardEvaluatorPipeline:
    """Short-circuiting deterministic evaluator from Depth 0 up to target_depth."""

    def __init__(
        self,
        gates: Dict[EvalDepth, BaseGate],
        compressor: LogCompressor,
        pareto: ParetoRegistry,
    ) -> None:
        self.gates = gates
        self.compressor = compressor
        self.pareto = pareto

    def run_preflight_mutation_audit(self, pack: ProjectPackSpec) -> float:
        """Run Yosys mutate audit; returns mutation capture rate (requires >= 0.95)."""
        if EvalDepth.PRE_FLIGHT in self.gates:
            res = self.gates[EvalDepth.PRE_FLIGHT].evaluate(
                worktree_path=".",
                pack=pack,
                pdk=TechSpec(
                    pdk_name="sky130hd",
                    time_unit_to_ns=1.0,
                    area_unit_to_um2=1.0,
                    power_unit_to_mw=1.0,
                ),
                resolved_cfg=ResolvedIR(data={}),
            )
            return float(res.metrics.get("mutation_capture_rate", 0.0))
        return 1.0

    def evaluate(
        self,
        worktree_path: str,
        target_depth: EvalDepth,
        pack: ProjectPackSpec,
        pdk: TechSpec,
        resolved_cfg: ResolvedIR,
    ) -> DiagnosticPayload:
        start = time.monotonic()
        max_reached = EvalDepth.DEPTH_0_LINT_IFACE
        last_metrics: Dict[str, object] = {}

        ordered_depths: List[EvalDepth] = [
            d
            for d in (
                EvalDepth.DEPTH_0_LINT_IFACE,
                EvalDepth.DEPTH_1_FUNC_SIM,
                EvalDepth.DEPTH_2_FORMAL_EQ,
                EvalDepth.DEPTH_3_SHALLOW_SYN,
                EvalDepth.DEPTH_4_DEEP_PAR_STA,
            )
            if d.value <= target_depth.value and d in self.gates
        ]

        for depth in ordered_depths:
            result = self.gates[depth].evaluate(worktree_path, pack, pdk, resolved_cfg)
            max_reached = depth
            last_metrics.update(result.metrics)
            if not result.passed:
                items = self.compressor.compress_sta_and_rtl(result.raw_log, worktree_path)
                summary = self.compressor.format_under_token_budget(items, max_tokens=150)
                return DiagnosticPayload(
                    status_code=result.status_code,
                    max_depth_reached=max_reached,
                    duration_sec=time.monotonic() - start,
                    delta_metrics=DeltaMetrics(pareto_relation=ParetoRelation.INELIGIBLE),
                    bottleneck_map=items,
                    suggested_transition=StateId.S1_CORRECTNESS_REPAIR,
                    compressed_summary=summary or result.status_code.value,
                )

        delta = DeltaMetrics(
            area_um2=last_metrics.get("area_um2"),  # type: ignore[arg-type]
            wns_ns=last_metrics.get("wns_ns"),  # type: ignore[arg-type]
            tns_ns=last_metrics.get("tns_ns"),  # type: ignore[arg-type]
            power_mw=last_metrics.get("power_mw"),  # type: ignore[arg-type]
            fom=last_metrics.get("fom"),  # type: ignore[arg-type]
        )
        rel = self.pareto.evaluate_candidate(delta)
        delta = delta.model_copy(update={"pareto_relation": rel})

        status = (
            StatusCode.PASS_DEEP
            if target_depth == EvalDepth.DEPTH_4_DEEP_PAR_STA
            else StatusCode.PASS_SHALLOW
        )
        return DiagnosticPayload(
            status_code=status,
            max_depth_reached=max_reached,
            duration_sec=time.monotonic() - start,
            delta_metrics=delta,
            bottleneck_map=[],
            suggested_transition=StateId.S2_BOTTLENECK_DIAGNOSE,
            compressed_summary=f"{status.value} at depth {max_reached.value} ({rel.value})",
        )
