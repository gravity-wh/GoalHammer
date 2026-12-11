from goalhammer.core import (
    BudgetLedger,
    MiniSweKernel,
    PromptAssembler,
    SandboxRunner,
    StateMachineOrchestrator,
    WorktreeManager,
)
from goalhammer.evaluators import HardEvaluatorPipeline, LogCompressor, ParetoRegistry
from goalhammer.memory import OfflineSkillDistiller, SkillRegistry, TrajectoryRecorder
from goalhammer.packs import PathGuard
from goalhammer.schemas import (
    DeltaMetrics,
    DiagnosticPayload,
    EvalDepth,
    GoalConfig,
    InvariantSpec,
    ObjectiveAxis,
    StateId,
    StatusCode,
)


def test_orchestrator_transitions_and_mutation_guard(tmp_path):
    goal = GoalConfig(
        goal_id="g1",
        invariants=InvariantSpec(),
        objectives=[ObjectiveAxis(metric="fom", direction="maximize")],
        max_repair_retries=2,
    )
    orch = StateMachineOrchestrator(
        kernel=MiniSweKernel(SandboxRunner(PathGuard(str(tmp_path), ["rtl/"])), PromptAssembler()),
        evaluator=HardEvaluatorPipeline({}, LogCompressor(), ParetoRegistry(goal)),
        worktree=WorktreeManager(str(tmp_path)),
        pareto=ParetoRegistry(goal),
        trajectory=TrajectoryRecorder(str(tmp_path / "traj.jsonl")),
        skill_registry=SkillRegistry(str(tmp_path / "skills.json")),
        distiller=OfflineSkillDistiller(),
        ledger=BudgetLedger(goal, trace_path=str(tmp_path / "trace.jsonl")),
        goal=goal,
    )

    err_diag = DiagnosticPayload(
        status_code=StatusCode.ERR_SYNTAX,
        max_depth_reached=EvalDepth.DEPTH_0_LINT_IFACE,
        duration_sec=0.1,
        delta_metrics=DeltaMetrics(),
        compressed_summary="syntax error",
    )
    assert orch.step_transition(StateId.S3_SHALLOW_RTL_EXPLORE, err_diag) == StateId.S1_CORRECTNESS_REPAIR
    assert orch.step_transition(StateId.S1_CORRECTNESS_REPAIR, err_diag) == StateId.S5_JUMP_OR_ESCALATE

    assert orch._guard_file_mutations(StateId.S0_INIT_BASELINE, ["rtl/a.sv"]) is False
    assert orch._guard_file_mutations(StateId.S1_CORRECTNESS_REPAIR, ["patch.yml"]) is False
    assert orch._guard_file_mutations(StateId.S1_CORRECTNESS_REPAIR, ["rtl/a.sv"]) is True
