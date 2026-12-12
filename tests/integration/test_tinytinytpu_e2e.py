"""End-to-end integration test for tinytinytpu_co: S0 -> S2 -> S3 -> S1 -> S4 -> S6 -> distill."""

from pathlib import Path
from typing import Dict

from goalhammer.configs.resolver import ResolvedIR
from goalhammer.core import (
    BudgetLedger,
    MiniSweKernel,
    PromptAssembler,
    SandboxRunner,
    StateMachineOrchestrator,
    WorktreeManager,
)
from goalhammer.evaluators import (
    BaseGate,
    GateResult,
    HardEvaluatorPipeline,
    LogCompressor,
    ParetoRegistry,
)
from goalhammer.memory import OfflineSkillDistiller, SkillRegistry, TrajectoryRecorder
from goalhammer.packs import PackLoader, PathGuard
from goalhammer.plugins.pdks import Sky130HdPdkPlugin
from goalhammer.schemas import (
    GoalConfig,
    InvariantSpec,
    ObjectiveAxis,
    ProjectPackSpec,
    TechSpec,
)
from goalhammer.schemas.state import EvalDepth, StateId, StatusCode


class _ScriptedGate(BaseGate):
    """Deterministic gate simulating S0->S2->S3->S1->S4->S6."""

    def __init__(self, depth: EvalDepth, outcomes: list[GateResult]) -> None:
        self.depth = depth
        self._outcomes = list(outcomes)
        self._idx = 0

    def evaluate(
        self, worktree_path: str, pack: ProjectPackSpec, pdk: TechSpec, resolved_cfg: ResolvedIR
    ) -> GateResult:
        res = self._outcomes[min(self._idx, len(self._outcomes) - 1)]
        self._idx += 1
        return res


def test_tinytinytpu_e2e_closed_loop(tmp_path):
    pack = PackLoader().load(str(Path(__file__).resolve().parents[2] / "packs/tinytinytpu_co"))
    pdk = Sky130HdPdkPlugin().get_tech_spec()
    goal = GoalConfig(
        goal_id="tpu_e2e",
        invariants=InvariantSpec(),
        objectives=[
            ObjectiveAxis(metric="area_um2", direction="minimize", priority_weight=1.0),
            ObjectiveAxis(metric="fom", direction="maximize", priority_weight=1.0),
        ],
    )

    pass_shallow = GateResult(
        passed=True,
        status_code=StatusCode.PASS_SHALLOW,
        metrics={"area_um2": 120.0, "fom": 4.2},
    )
    fail_syntax = GateResult(
        passed=False,
        status_code=StatusCode.ERR_SYNTAX,
        raw_log="Startpoint: a_reg Endpoint: acc_out rtl/tpu_mac.sv:10 slack: -0.35",
    )
    pass_deep = GateResult(
        passed=True,
        status_code=StatusCode.PASS_DEEP,
        metrics={"area_um2": 110.0, "fom": 6.0},
    )

    # Sequence of calls to Depth 0..4:
    # Step 0 (S0): pass_shallow -> S2
    # Step 1 (S2): pass_shallow -> S3
    # Step 2 (S3): fail_syntax  -> S1
    # Step 3 (S1): pass_shallow -> S2
    # Step 4 (S2): pass_shallow -> S3
    # Step 5 (S3): pass_shallow (Dominates) -> S4
    # Step 6 (S4): pass_deep -> S6
    gates: Dict[EvalDepth, BaseGate] = {
        EvalDepth.DEPTH_0_LINT_IFACE: _ScriptedGate(
            EvalDepth.DEPTH_0_LINT_IFACE,
            [pass_shallow, pass_shallow, fail_syntax, pass_shallow, pass_shallow, pass_shallow, pass_deep],
        ),
        EvalDepth.DEPTH_3_SHALLOW_SYN: _ScriptedGate(
            EvalDepth.DEPTH_3_SHALLOW_SYN,
            [pass_shallow, pass_shallow, pass_shallow, pass_shallow, pass_deep],
        ),
        EvalDepth.DEPTH_4_DEEP_PAR_STA: _ScriptedGate(
            EvalDepth.DEPTH_4_DEEP_PAR_STA,
            [pass_deep],
        ),
    }

    pareto = ParetoRegistry(goal)
    traj_path = tmp_path / "trajectory.jsonl"
    skills_path = tmp_path / "skills.json"
    orch = StateMachineOrchestrator(
        kernel=MiniSweKernel(
            SandboxRunner(PathGuard(str(tmp_path), pack.writable_whitelist)),
            PromptAssembler(),
            llm_fn=lambda msgs: "```bash\necho ok\n```",
            work_dir=str(tmp_path),
        ),
        evaluator=HardEvaluatorPipeline(gates, LogCompressor(), pareto),
        worktree=WorktreeManager(str(tmp_path)),
        pareto=pareto,
        trajectory=TrajectoryRecorder(str(traj_path)),
        skill_registry=SkillRegistry(str(skills_path)),
        distiller=OfflineSkillDistiller(),
        ledger=BudgetLedger(goal, trace_path=str(tmp_path / "trace.jsonl")),
        goal=goal,
    )

    orch.run(pack, pdk)
    steps = TrajectoryRecorder(str(traj_path)).load_episode()
    states = [s.state_before for s in steps]
    assert StateId.S0_INIT_BASELINE in states
    assert StateId.S1_CORRECTNESS_REPAIR in states
    assert StateId.S2_BOTTLENECK_DIAGNOSE in states
    assert StateId.S3_SHALLOW_RTL_EXPLORE in states
    assert StateId.S4_DEEP_BACKEND_VALIDATE in states
    assert steps[-1].state_after == StateId.S6_CONVERGED_OR_HALT
    assert skills_path.exists()
