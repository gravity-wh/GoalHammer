"""StateMachineOrchestrator: deterministic 7-state orchestration with S2 injection and S6 distillation."""

from __future__ import annotations

from pathlib import Path
from typing import List

from goalhammer.configs.resolver import ResolvedIR
from goalhammer.core.kernel import MiniSweKernel
from goalhammer.core.ledger import BudgetLedger
from goalhammer.core.worktree import WorktreeManager
from goalhammer.evaluators.pareto import ParetoEntry, ParetoRegistry
from goalhammer.evaluators.pipeline import HardEvaluatorPipeline
from goalhammer.memory.distiller import OfflineSkillDistiller
from goalhammer.memory.skill_registry import SkillRegistry
from goalhammer.memory.trajectory import TrajectoryRecorder
from goalhammer.schemas.diagnostic import DiagnosticPayload
from goalhammer.schemas.goal import GoalConfig
from goalhammer.schemas.memory import TrajectoryStep
from goalhammer.schemas.pack import ProjectPackSpec
from goalhammer.schemas.pdk import TechSpec
from goalhammer.schemas.state import EvalDepth, ParetoRelation, StateId, StatusCode


class StateMachineOrchestrator:
    """Deterministic 7-state outer loop controlling MiniSweKernel."""

    def __init__(
        self,
        kernel: MiniSweKernel,
        evaluator: HardEvaluatorPipeline,
        worktree: WorktreeManager,
        pareto: ParetoRegistry,
        trajectory: TrajectoryRecorder,
        skill_registry: SkillRegistry,
        distiller: OfflineSkillDistiller,
        ledger: BudgetLedger,
        goal: GoalConfig,
    ) -> None:
        self.kernel = kernel
        self.evaluator = evaluator
        self.worktree = worktree
        self.pareto = pareto
        self.trajectory = trajectory
        self.skill_registry = skill_registry
        self.distiller = distiller
        self.ledger = ledger
        self.goal = goal
        self._repair_retries = 0

    def run(self, initial_pack: ProjectPackSpec, pdk: TechSpec) -> List[ParetoEntry]:
        """Execute S0 -> S1-S5 controlled transitions -> S6 offline distillation."""
        static_prefix = self.kernel.prompt_assembler.build_static_prefix(
            initial_pack, self.goal, pdk
        )
        self.kernel.init_session(static_prefix)

        state = StateId.S0_INIT_BASELINE
        step_idx = 0
        parent_commit = "HEAD"

        while state != StateId.S6_CONVERGED_OR_HALT:
            if self.ledger.check_circuit_breaker() is not None:
                state = StateId.S6_CONVERGED_OR_HALT
                break

            target_depth = self._depth_for_state(state)
            diag = self.evaluator.evaluate(
                worktree_path=self.worktree.repo_root,
                target_depth=target_depth,
                pack=initial_pack,
                pdk=pdk,
                resolved_cfg=ResolvedIR(data={}),
            )

            injected, avoids = ([], [])
            if state == StateId.S2_BOTTLENECK_DIAGNOSE:
                injected, avoids = self.skill_registry.query_for_s2(
                    diag.bottleneck_map, pdk
                )

            suffix = self.kernel.prompt_assembler.build_dynamic_suffix(
                state=state,
                git_diff="",
                diag=diag,
                pareto_frontier=self.pareto.frontier,
                injected_skills=injected,
                avoid_warnings=avoids,
            )
            self.kernel.step(suffix)

            next_state = self.step_transition(state, diag)
            passed = diag.status_code in (StatusCode.PASS_SHALLOW, StatusCode.PASS_DEEP)
            candidate_commit: str | None = None
            if (Path(self.worktree.repo_root) / ".git").exists():
                if passed:
                    candidate_commit = self.worktree.gated_commit(
                        self.worktree.repo_root,
                        f"goalhammer: {state.value} -> {next_state.value}",
                        diag,
                        cost_usd=0.0,
                    )
                    parent_commit = candidate_commit
                else:
                    self.worktree.record_negative_sample(
                        self.worktree.repo_root,
                        diag.status_code.value,
                        diag,
                    )

            self.trajectory.append_step(
                TrajectoryStep(
                    step_index=step_idx,
                    parent_commit=parent_commit,
                    candidate_commit=candidate_commit,
                    state_before=state,
                    state_after=next_state,
                    action_diff_summary=diag.compressed_summary,
                    diagnostic=diag,
                    outcome_label="POSITIVE_COMMIT" if passed else "NEGATIVE_ROLLBACK",
                    cost_usd=0.0,
                    applied_skill_ids=[s.skill_id for s in injected],
                )
            )
            step_idx += 1
            state = next_state

        steps = self.trajectory.load_episode()
        new_skills = self.distiller.distill_from_episode(steps, initial_pack, pdk)
        self.distiller.merge_into_registry(new_skills, self.skill_registry)
        return self.pareto.frontier

    def step_transition(self, current_state: StateId, diag: DiagnosticPayload) -> StateId:
        """Deterministic state transition function based on status_code and ledger."""
        if self.ledger.check_circuit_breaker() is not None:
            return StateId.S6_CONVERGED_OR_HALT

        if diag.status_code in (
            StatusCode.ERR_SYNTAX,
            StatusCode.ERR_PORT_MISMATCH,
            StatusCode.ERR_FUNC_FAIL,
            StatusCode.ERR_EQUIV_VIOLATION,
        ):
            self._repair_retries += 1
            if self._repair_retries >= self.goal.max_repair_retries:
                return StateId.S5_JUMP_OR_ESCALATE
            return StateId.S1_CORRECTNESS_REPAIR

        self._repair_retries = 0

        if current_state == StateId.S0_INIT_BASELINE:
            return StateId.S2_BOTTLENECK_DIAGNOSE
        if current_state == StateId.S1_CORRECTNESS_REPAIR:
            return StateId.S2_BOTTLENECK_DIAGNOSE
        if current_state == StateId.S2_BOTTLENECK_DIAGNOSE:
            return StateId.S3_SHALLOW_RTL_EXPLORE
        if current_state == StateId.S3_SHALLOW_RTL_EXPLORE:
            if diag.delta_metrics.pareto_relation in (
                ParetoRelation.DOMINATES,
                ParetoRelation.NON_DOMINATED,
            ):
                return StateId.S4_DEEP_BACKEND_VALIDATE
            effort = self.ledger.update_patience(improved=False)
            if effort == "high":
                return StateId.S5_JUMP_OR_ESCALATE
            return StateId.S2_BOTTLENECK_DIAGNOSE
        if current_state == StateId.S4_DEEP_BACKEND_VALIDATE:
            if diag.status_code == StatusCode.PASS_DEEP:
                self.ledger.update_patience(improved=True)
                return StateId.S6_CONVERGED_OR_HALT
            return StateId.S2_BOTTLENECK_DIAGNOSE
        if current_state == StateId.S5_JUMP_OR_ESCALATE:
            return StateId.S6_CONVERGED_OR_HALT
        return StateId.S6_CONVERGED_OR_HALT

    def _guard_file_mutations(self, state: StateId, changed_files: List[str]) -> bool:
        """Enforce state-level file mutation rules (S0 read-only, S1 no patch.yml)."""
        if state == StateId.S0_INIT_BASELINE:
            return len(changed_files) == 0
        if state == StateId.S1_CORRECTNESS_REPAIR:
            return all(not f.endswith("patch.yml") for f in changed_files)
        return True

    @staticmethod
    def _depth_for_state(state: StateId) -> EvalDepth:
        if state == StateId.S1_CORRECTNESS_REPAIR:
            return EvalDepth.DEPTH_2_FORMAL_EQ
        if state in (StateId.S3_SHALLOW_RTL_EXPLORE, StateId.S2_BOTTLENECK_DIAGNOSE):
            return EvalDepth.DEPTH_3_SHALLOW_SYN
        if state == StateId.S4_DEEP_BACKEND_VALIDATE:
            return EvalDepth.DEPTH_4_DEEP_PAR_STA
        return EvalDepth.DEPTH_2_FORMAL_EQ
