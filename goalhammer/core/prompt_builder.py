"""PromptAssembler: cache-friendly static prefix + S2 conditional skill/avoid suffix."""

from __future__ import annotations

from typing import List, Sequence

from goalhammer.evaluators.pareto import ParetoEntry
from goalhammer.schemas.diagnostic import DiagnosticPayload
from goalhammer.schemas.goal import GoalConfig
from goalhammer.schemas.memory import PatternStrategySkill
from goalhammer.schemas.pack import ProjectPackSpec
from goalhammer.schemas.pdk import TechSpec
from goalhammer.schemas.state import StateId


class PromptAssembler:
    """Build invariant static prefix for Prompt Cache and state-aware dynamic suffix."""

    def build_static_prefix(
        self, pack: ProjectPackSpec, goal: GoalConfig, pdk: TechSpec
    ) -> List[dict]:
        """Construct invariant static message prefix (harness, invariants, PDK, RTL list)."""
        system_content = (
            f"GoalHammer Agent | pack={pack.pack_id} | top={pack.top_module} | "
            f"pdk={pdk.pdk_name} | goal={goal.goal_id}\n"
            f"Invariants: preserve_ports={goal.invariants.preserve_ports}, "
            f"preserve_latency={goal.invariants.preserve_latency_cycles}, "
            f"require_formal_equiv={goal.invariants.require_formal_equiv}\n"
            f"RTL files: {', '.join(pack.rtl_files)}"
        )
        return [{"role": "system", "content": system_content}]

    def build_dynamic_suffix(
        self,
        state: StateId,
        git_diff: str,
        diag: DiagnosticPayload,
        pareto_frontier: List[ParetoEntry],
        injected_skills: Sequence[PatternStrategySkill] = (),
        avoid_warnings: Sequence[PatternStrategySkill] = (),
    ) -> dict:
        """Build incremental dynamic suffix; inject skills/avoid warnings only in S2."""
        parts = [
            f"State: {state.value}",
            f"Diagnostic ({diag.status_code.value}): {diag.compressed_summary}",
            f"Pareto frontier size: {len(pareto_frontier)}",
        ]
        if git_diff.strip():
            parts.append(f"Diff:\n{git_diff[:600]}")

        if state == StateId.S2_BOTTLENECK_DIAGNOSE:
            if injected_skills:
                skills_txt = "\n".join(
                    f"- [{s.confidence.value}] {s.pattern_name}: {s.strategy_summary}"
                    for s in injected_skills
                )
                parts.append(f"Recommended Strategies:\n{skills_txt}")
            if avoid_warnings:
                avoid_txt = "\n".join(
                    f"- [AVOID] {a.pattern_name}: {a.avoid_reason or a.strategy_summary}"
                    for a in avoid_warnings
                )
                parts.append(f"Avoid Warnings:\n{avoid_txt}")

        return {"role": "user", "content": "\n\n".join(parts)}
