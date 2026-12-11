import pytest

from goalhammer.core import SandboxRunner
from goalhammer.exceptions import SecurityViolationError
from goalhammer.memory import TrajectoryRecorder
from goalhammer.packs import PathGuard
from goalhammer.schemas import (
    DeltaMetrics,
    DiagnosticPayload,
    EvalDepth,
    StateId,
    StatusCode,
    TrajectoryStep,
)


def test_path_guard_blocks_traversal_and_non_whitelist(tmp_path):
    (tmp_path / "rtl").mkdir()
    guard = PathGuard(str(tmp_path), ["rtl/", "verif/"])

    allowed = guard.assert_writable("rtl/top.sv")
    assert allowed.endswith("rtl/top.sv")

    with pytest.raises(SecurityViolationError):
        guard.assert_writable("../outside.sv")

    with pytest.raises(SecurityViolationError):
        guard.assert_writable("evaluators/pipeline.py")


def test_sandbox_strips_credentials_and_rejects_shell_true(tmp_path):
    runner = SandboxRunner(PathGuard(str(tmp_path), ["rtl/"]))
    clean = runner.sanitize_env({"PATH": "/usr/bin", "OPENAI_API_KEY": "sk-secret123456789"})
    assert "PATH" in clean
    assert "OPENAI_API_KEY" not in clean

    with pytest.raises(SecurityViolationError):
        runner.run(["echo", "hi"], cwd=str(tmp_path), shell=True)


def test_trajectory_recorder_redacts_secrets(tmp_path):
    rec = TrajectoryRecorder(str(tmp_path / "traj.jsonl"))
    step = TrajectoryStep(
        step_index=0,
        parent_commit="abc",
        state_before=StateId.S0_INIT_BASELINE,
        state_after=StateId.S2_BOTTLENECK_DIAGNOSE,
        action_diff_summary="leaked sk-1234567890abcdef",
        diagnostic=DiagnosticPayload(
            status_code=StatusCode.PASS_SHALLOW,
            max_depth_reached=EvalDepth.DEPTH_2_FORMAL_EQ,
            duration_sec=0.1,
            delta_metrics=DeltaMetrics(),
            compressed_summary="ok",
        ),
        outcome_label="POSITIVE_COMMIT",
        cost_usd=0.0,
    )
    rec.append_step(step)
    loaded = rec.load_episode()
    assert "[REDACTED]" in loaded[0].action_diff_summary
    assert "sk-1234567890abcdef" not in loaded[0].action_diff_summary
