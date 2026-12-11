"""Test the skeleton against the contracts, not against Hammer.

Every assertion here maps to a claim the design makes.  If one of these breaks,
the design broke - not just the code.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from goalhammer.activity import (
    ACTIVITIES,
    NOP_PLUGIN,
    SELECTOR_KEY,
    ActivityError,
    all_specs,
    is_signoff,
    plugin_of,
    spec_for,
)
from goalhammer.activity.invocation import InvocationError, build_invocation
from goalhammer.eval import FAIL, GATES, PASS, UNKNOWN, Observation, Verdict, run_activity
from goalhammer.goal import Budget, Goal, GoalError, Target, load_goal
from goalhammer.project import Project, ProjectError


# -- activity layer ---------------------------------------------------------

def test_eight_activities_exactly():
    assert ACTIVITIES == ("synthesis", "par", "drc", "lvs", "sim", "power", "formal", "timing")


def test_unknown_activity_is_rejected():
    with pytest.raises(ActivityError):
        spec_for("place_and_route")
    with pytest.raises(ActivityError):
        spec_for("lint")  # deliberately not an activity: Hammer has no lint slot


def test_every_activity_has_selector_and_nop():
    for a in ACTIVITIES:
        assert SELECTOR_KEY[a].startswith("vlsi.core.")
        assert NOP_PLUGIN[a].startswith("hammer.")
        assert plugin_of(a) == SELECTOR_KEY[a]


def test_every_declared_gate_is_implemented():
    """A gate name in an activity spec must have a callable, or the reviewer is
    being shown a promise the evaluator cannot keep."""
    declared = {g for s in all_specs() for g in s.gates}
    implemented = set(GATES)
    assert declared <= implemented, "unimplemented gates: %s" % (declared - implemented)


def test_every_activity_has_a_release_gate():
    for s in all_specs():
        assert "%s.release" % s.name in s.gates


def test_signoff_classification():
    assert is_signoff("drc") and is_signoff("lvs") and is_signoff("timing") and is_signoff("power")
    assert not is_signoff("synthesis") and not is_signoff("par") and not is_signoff("sim")


# -- goal -------------------------------------------------------------------

def _goal(**kw):
    base = dict(name="t", design="tiny-tpu", technology="hammer.technology.nangate45",
                activities=("synthesis", "par"))
    base.update(kw)
    return Goal(**base)


def test_goal_rejects_unknown_activity():
    with pytest.raises(GoalError):
        _goal(activities=("synthesis", "tapeout"))


def test_goal_rejects_empty_activity_list():
    with pytest.raises(GoalError):
        _goal(activities=())


def test_goal_splits_hard_and_soft():
    g = _goal(targets=(
        Target("area_um2", "<=", 83000, kind="hard"),
        Target("wns_ns", ">=", 0, kind="hard"),
        Target("power_mw", "<=", 100, kind="soft"),
    ))
    assert len(g.hard_targets) == 2
    assert len(g.soft_targets) == 1


def test_target_rejects_bad_op_and_kind():
    with pytest.raises(GoalError):
        Target("area", "~", 1)
    with pytest.raises(GoalError):
        Target("area", "<=", 1, kind="preferred")


def test_budget_exhaustion_messages():
    b = Budget(max_rounds=3, max_wall_seconds=0, max_activity_runs=10)
    assert b.exhausted(rounds=3) == "max_rounds (3)"
    assert b.exhausted(rounds=2) is None
    assert b.exhausted(activity_runs=10) == "max_activity_runs (10)"


def test_load_goal_rejects_unknown_key(tmp_path: Path):
    p = tmp_path / "goal.yaml"
    p.write_text(
        "name: t\ndesign: d\ntechnology: hammer.technology.nop\n"
        "activites: [synthesis]\n",  # typo
        encoding="utf-8",
    )
    with pytest.raises(GoalError) as ei:
        load_goal(p)
    assert "unknown key" in str(ei.value)


# -- project ----------------------------------------------------------------

def test_project_config_carries_only_plugin_selection(tmp_path: Path):
    proj = Project(root=tmp_path, goal=_goal())
    cfg = proj.hammer_config()
    assert cfg["vlsi.builtins"]["is_complete"] is True
    assert cfg["vlsi.core"]["synthesis_tool"] == "hammer.synthesis.nop"
    assert cfg["vlsi.core"]["par_tool"] == "hammer.par.nop"
    # Activities the goal did not ask for are not written at all.
    assert "drc_tool" not in cfg["vlsi.core"]


def test_project_rejects_unknown_plugin_activity(tmp_path: Path):
    with pytest.raises(ProjectError):
        Project(root=tmp_path, goal=_goal(), plugins={"tapeout": "x.y"})


def test_project_config_is_loadable_yaml(tmp_path: Path):
    import yaml

    proj = Project(root=tmp_path, goal=_goal())
    path = proj.write_config()
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert data["vlsi.core"]["synthesis_tool"] == "hammer.synthesis.nop"


# -- invocation -------------------------------------------------------------

def test_invocation_uses_p_not_e():
    """`-e` is not re-emitted into the release; anything that must survive into
    `*-output.json` has to go through `-p`."""
    inv = build_invocation(activity="synthesis", project_configs=["a.yml"], obj_dir="obj")
    assert inv.argv[0] == "hammer-vlsi"
    assert inv.argv[1] == "synthesis"
    assert "-p" in inv.argv and "a.yml" in inv.argv
    assert "-e" not in inv.argv
    assert "--obj_dir" in inv.argv


def test_invocation_obj_dir_always_explicit():
    inv = build_invocation(activity="par", project_configs=["a.yml"], obj_dir="/x/obj")
    i = inv.argv.index("--obj_dir")
    assert inv.argv[i + 1] == "/x/obj"


def test_invocation_names_output_per_activity():
    a = build_invocation(activity="synthesis", project_configs=["a.yml"], obj_dir="obj")
    b = build_invocation(activity="par", project_configs=["a.yml"], obj_dir="obj")
    assert "gh-synthesis-output.json" in a.argv
    assert "gh-par-output.json" in b.argv


def test_invocation_step_flags_are_aliases():
    inv = build_invocation(
        activity="synthesis", project_configs=["a.yml"], obj_dir="obj",
        from_step="elaborate", to_step="syn_map",
    )
    assert "--from_step" in inv.argv and "elaborate" in inv.argv
    assert "--to_step" in inv.argv and "syn_map" in inv.argv


def test_invocation_rejects_unknown_activity():
    with pytest.raises(InvocationError):
        build_invocation(activity="lint", project_configs=["a"], obj_dir="o")


def test_invocation_requires_a_config():
    with pytest.raises(InvocationError):
        build_invocation(activity="synthesis", project_configs=[], obj_dir="o")


# -- evaluator --------------------------------------------------------------

def test_missing_release_is_unknown_not_fail(tmp_path: Path):
    verdicts = run_activity("synthesis", str(tmp_path))
    release = next(v for v in verdicts if v.gate == "synthesis.release")
    assert release.state == UNKNOWN
    assert release.blocking  # unknown blocks, but is not reported as a failure


def test_truncated_release_is_fail_not_crash(tmp_path: Path):
    (tmp_path / "synthesis-output.json").write_text('{"synthesis": {"outp', encoding="utf-8")
    verdicts = run_activity("synthesis", str(tmp_path))
    release = next(v for v in verdicts if v.gate == "synthesis.release")
    assert release.state == FAIL
    assert "unreadable" in release.reason


def test_complete_release_passes(tmp_path: Path):
    rel = {
        "vlsi.builtins": {"is_complete": True},
        "synthesis": {"outputs": {
            "output_files": ["mapped.v"],
            "output_sdc": "mapped.sdc",
            "output_all_regs": None,
            "output_seq_cells": None,
            "sdf_file": None,
        }},
    }
    (tmp_path / "synthesis-output.json").write_text(json.dumps(rel), encoding="utf-8")
    by_gate = {v.gate: v for v in run_activity("synthesis", str(tmp_path))}
    assert by_gate["synthesis.release"].state == PASS
    assert by_gate["syn.ppa_present"].state == PASS


def test_netlist_without_sdc_is_unknown(tmp_path: Path):
    rel = {
        "vlsi.builtins": {"is_complete": True},
        "synthesis": {"outputs": {"output_files": ["mapped.v"]}},
    }
    (tmp_path / "synthesis-output.json").write_text(json.dumps(rel), encoding="utf-8")
    by_gate = {v.gate: v for v in run_activity("synthesis", str(tmp_path))}
    assert by_gate["syn.ppa_present"].state == UNKNOWN


def test_verdict_is_immutable():
    v = Verdict("g", PASS, {"a": 1}, "ok")
    with pytest.raises(Exception):
        v.state = FAIL  # type: ignore[misc]
