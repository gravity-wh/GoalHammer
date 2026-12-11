from goalhammer.core import PromptAssembler
from goalhammer.memory import OfflineSkillDistiller, SkillRegistry
from goalhammer.plugins.pdks import Sky130HdPdkPlugin
from goalhammer.schemas import (
    BottleneckItem,
    DeltaMetrics,
    DiagnosticPayload,
    EvalDepth,
    GoalConfig,
    InvariantSpec,
    ObjectiveAxis,
    ProjectPackSpec,
    SkillConfidence,
    StateId,
    StatusCode,
    TrajectoryStep,
)


def _make_pack():
    return ProjectPackSpec(
        pack_id="tinytinytpu",
        top_module="tpu_top",
        rtl_files=["rtl/tpu_top.sv"],
        hidden_test_entrypoint="verif/test_hidden.py",
        harness_md_path="harness.md",
    )


def test_distiller_and_s2_conditional_injection(tmp_path):
    pdk = Sky130HdPdkPlugin().get_tech_spec()
    pack = _make_pack()
    registry = SkillRegistry(str(tmp_path / "skills.json"))
    distiller = OfflineSkillDistiller()

    pos_diag = DiagnosticPayload(
        status_code=StatusCode.PASS_SHALLOW,
        max_depth_reached=EvalDepth.DEPTH_3_SHALLOW_SYN,
        duration_sec=1.0,
        delta_metrics=DeltaMetrics(fom=6.5),
        bottleneck_map=[
            BottleneckItem(
                module="tpu_top",
                signal_or_path="ctrl_fsm",
                metric_name="wns_ns",
                severity_value=0.4,
                summary="High fanout on ctrl_fsm",
            )
        ],
        compressed_summary="PASS_SHALLOW",
    )
    neg_diag = DiagnosticPayload(
        status_code=StatusCode.ERR_EQUIV_VIOLATION,
        max_depth_reached=EvalDepth.DEPTH_2_FORMAL_EQ,
        duration_sec=0.5,
        delta_metrics=DeltaMetrics(fom=-2.0),
        bottleneck_map=[
            BottleneckItem(
                module="tpu_top",
                signal_or_path="ctrl_fsm",
                metric_name="wns_ns",
                severity_value=0.4,
                summary="Equiv failed",
            )
        ],
        compressed_summary="ERR_EQUIV_VIOLATION",
    )

    steps = [
        TrajectoryStep(
            step_index=0,
            parent_commit="abc123",
            candidate_commit="def456",
            state_before=StateId.S3_SHALLOW_RTL_EXPLORE,
            state_after=StateId.S4_DEEP_BACKEND_VALIDATE,
            action_diff_summary="Pipeline ctrl_fsm by 1 stage",
            diagnostic=pos_diag,
            outcome_label="POSITIVE_COMMIT",
            cost_usd=0.02,
        ),
        TrajectoryStep(
            step_index=1,
            parent_commit="abc123",
            candidate_commit=None,
            state_before=StateId.S3_SHALLOW_RTL_EXPLORE,
            state_after=StateId.S1_CORRECTNESS_REPAIR,
            action_diff_summary="Remove reset from ctrl_fsm",
            diagnostic=neg_diag,
            outcome_label="NEGATIVE_ROLLBACK",
            cost_usd=0.01,
        ),
    ]

    skills = distiller.distill_from_episode(steps, pack, pdk)
    distiller.merge_into_registry(skills, registry)

    pos_hits, avoid_hits = registry.query_for_s2(pos_diag.bottleneck_map, pdk)
    assert len(pos_hits) == 1 and pos_hits[0].confidence == SkillConfidence.HIGH
    assert len(avoid_hits) == 1 and avoid_hits[0].avoid_flag is True

    assembler = PromptAssembler()
    goal = GoalConfig(
        goal_id="g1",
        invariants=InvariantSpec(),
        objectives=[ObjectiveAxis(metric="fom", direction="maximize")],
    )
    prefix = assembler.build_static_prefix(pack, goal, pdk)
    assert len(prefix) == 1

    s2_msg = assembler.build_dynamic_suffix(
        StateId.S2_BOTTLENECK_DIAGNOSE, "", pos_diag, [], pos_hits, avoid_hits
    )
    assert "Recommended Strategies:" in s2_msg["content"]
    assert "Avoid Warnings:" in s2_msg["content"]

    s3_msg = assembler.build_dynamic_suffix(
        StateId.S3_SHALLOW_RTL_EXPLORE, "", pos_diag, [], pos_hits, avoid_hits
    )
    assert "Recommended Strategies:" not in s3_msg["content"]
