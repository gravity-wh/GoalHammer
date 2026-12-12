"""Controlled-variable discipline: the pair is legal only if one knob moved.

The gates are the part of 表3 that cannot be eyeballed: a pair whose two arms
were synthesised against different PVT, or whose "width experiment" quietly also
changed the structure, produces a delta that reads perfectly and means nothing.
These tests pin each refusal, plus the guidance half (binding constraint,
elasticity, next-knob queue ordering).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from goalhammer.evaluator import controlled as cv


def _sim(path: Path, *, lat: int = 9665, ld: int = 768, rmse: float = 0.00019,
         maxae: float = 0.00061, mism: int = 0, status: str = "PASS") -> Path:
    doc = {"goalhammer.simflow": {"passed": status == "PASS", "runs": [
        {"name": "random", "status": status, "ok": status == "PASS",
         "lat_max": lat, "ld": ld, "rmse": rmse, "maxae": maxae, "mism": mism}]}}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def _syn(path: Path, *, area: float = 171005.0, power: float = 40.5459,
         clk: float = 100.0, wns: float = 0.0, cells: int = 57690,
         regs: int = 25357, pvt: str = "TT_25C_1V10") -> Path:
    doc = {"synthesis": {"outputs": {"area": area, "power_mw": power,
                                     "fmax_mhz": clk, "wns_ns": wns,
                                     "cells": cells, "registers": regs}}}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")
    path.parent.joinpath("metrics.csv").write_text(
        "pvt,%s\nclk_mhz,%s\ndynamic_mw,%.4f\nleakage_mw,0.0147\n"
        % (pvt, clk, power - 0.0147), encoding="utf-8")
    return path


def _pair(tmp: Path, *, before_vars=None, after_vars=None, changed="numeric_format",
          before_sim=None, after_sim=None, before_syn=None, after_syn=None,
          conditions=None, next_items=None) -> Path:
    bv = {"pdk": "SC9MC", "pvt": "TT_25C_1V10", "clock_mhz": "100",
          "structure": "serial", "numeric_format": "16/13"}
    av = dict(bv); av["numeric_format"] = "10/7"
    bv = {**bv, **(before_vars or {})}
    av = {**av, **(after_vars or {})}
    doc = {
        "name": "t", "changed": changed, "repo_root": str(tmp),
        "conditions": conditions if conditions is not None else
        {"pdk": "SC9MC", "pvt": "TT_25C_1V10", "clock_mhz": "100"},
        "before": {"label": "B", "variables": bv,
                   "sim": str(before_sim or _sim(tmp / "b-sim.json")),
                   "syn": str(before_syn or _syn(tmp / "b" / "synthesis-output.json"))},
        "after": {"label": "A", "variables": av,
                  "sim": str(after_sim or _sim(tmp / "a-sim.json",
                                               rmse=0.002249, maxae=0.00857)),
                  "syn": str(after_syn or _syn(tmp / "a" / "synthesis-output.json",
                                               area=110000.0, power=26.0))},
        "next": next_items or [],
    }
    p = tmp / "plan.json"
    p.write_text(json.dumps(doc), encoding="utf-8")
    return p


def test_single_variable_passes_for_a_clean_pair(tmp_path: Path):
    pair = cv.load_pair(_pair(tmp_path))
    gate = cv.gate_single_variable(pair)
    assert gate.ok, gate.detail
    assert "numeric_format" in gate.detail


def test_two_changes_are_refused(tmp_path: Path):
    pair = cv.load_pair(_pair(tmp_path, after_vars={"lanes": "4"}))
    gate = cv.gate_single_variable(pair)
    assert not gate.ok
    assert "2" in gate.detail or "两个" in gate.detail


def test_claimed_knob_that_did_not_move_is_refused(tmp_path: Path):
    pair = cv.load_pair(_pair(tmp_path, changed="lut",
                              after_vars={"lut": "4"}))
    gate = cv.gate_single_variable(pair)
    assert not gate.ok
    assert "numeric_format" in gate.detail


def test_pvt_drift_between_arms_is_refused(tmp_path: Path):
    pair = cv.load_pair(_pair(
        tmp_path, after_syn=_syn(tmp_path / "a" / "synthesis-output.json",
                                 pvt="SS_125C_0V99")))
    gate = cv.gate_identity(pair)
    assert not gate.ok
    assert "PVT" in gate.detail


def test_clock_drift_is_refused(tmp_path: Path):
    pair = cv.load_pair(_pair(tmp_path))
    pair["after"].clk_mhz = 150.0
    gate = cv.gate_identity(pair)
    assert not gate.ok
    assert "频率" in gate.detail


def test_accuracy_guard_blocks_a_pair_that_spent_all_the_margin(tmp_path: Path):
    # 0.05 RMSE is legal (limit 0.06) but leaves 1.2x, below the 1.5x guard.
    pair = cv.load_pair(_pair(
        tmp_path, after_sim=_sim(tmp_path / "a-sim.json", rmse=0.05, maxae=0.15)))
    gate = cv.gate_accuracy(pair)
    assert not gate.ok
    assert "保护带" in gate.detail


def test_accuracy_gate_accepts_the_measured_width_pair(tmp_path: Path):
    pair = cv.load_pair(_pair(tmp_path))
    gate = cv.gate_accuracy(pair)
    assert gate.ok, gate.detail


def test_pareto_blocks_a_regression(tmp_path: Path):
    pair = cv.load_pair(_pair(
        tmp_path, after_syn=_syn(tmp_path / "a" / "synthesis-output.json",
                                 area=200000.0, power=48.0)))
    gate = cv.gate_pareto(pair)
    assert not gate.ok
    assert "area_um2" in gate.detail


def test_failing_arm_blocks_functional(tmp_path: Path):
    pair = cv.load_pair(_pair(
        tmp_path, after_sim=_sim(tmp_path / "a-sim.json", status="FAIL")))
    assert not cv.gate_functional(pair).ok


def test_diagnose_names_area_when_registers_dominate(tmp_path: Path):
    pair = cv.load_pair(_pair(tmp_path))
    d = cv.diagnose(pair["before"])
    assert d["accuracy_margin"] > 100          # ref has hundreds of x of margin
    assert "area" in d["binding"]


def test_elasticity_and_j(tmp_path: Path):
    pair = cv.load_pair(_pair(tmp_path))
    e = cv.elasticity(pair)
    assert e["area"] == pytest.approx(110000.0 / 171005.0 - 1.0, rel=1e-9)
    assert e["delay"] == pytest.approx(0.0)    # cycles unchanged -> no time gain
    assert e["j"] > 1.0


def test_queue_marks_unrunnable_experiments(tmp_path: Path):
    items = [
        {"name": "wb8", "changed": "numeric_format", "from": "10/7", "to": "8/5",
         "evidence": "measured", "projected": {"j_gain": 1.05}, "spends": ["accuracy"],
         "preconditions": [{"kind": "vectors", "cfg": "qb8qf5"}]},
        {"name": "lanes", "changed": "lanes", "from": "1", "to": "4",
         "evidence": "modeled", "projected": {"j_gain": 1.9}, "spends": ["area"],
         "preconditions": []},
    ]
    (tmp_path / "tb" / "vectors" / "s20260101").mkdir(parents=True)
    pair = cv.load_pair(_pair(tmp_path, next_items=items))
    q = cv.proposals(pair, cv.diagnose(pair["before"]), cv.elasticity(pair))
    by_name = {p["name"]: p for p in q}
    assert by_name["wb8"]["ready"] is False      # no vectors for qb8qf5 on disk
    assert by_name["lanes"]["ready"] is True
    assert q[0]["name"] == "lanes"               # runnable beats unrunnable


def test_queue_becomes_runnable_once_vectors_exist(tmp_path: Path):
    items = [{"name": "wb8", "changed": "numeric_format", "from": "10/7", "to": "8/5",
              "evidence": "measured", "projected": {"j_gain": 1.05},
              "preconditions": [{"kind": "vectors", "cfg": "qb8qf5"}]}]
    vec = tmp_path / "tb" / "vectors" / "s20260101"
    vec.mkdir(parents=True)
    (vec / "random_0_exp_qb8qf5.hex").write_text("0\n", encoding="utf-8")
    pair = cv.load_pair(_pair(tmp_path, next_items=items))
    q = cv.proposals(pair, cv.diagnose(pair["before"]), cv.elasticity(pair))
    assert q[0]["ready"] is True


def test_report_renders_table3_rows(tmp_path: Path):
    pair = cv.load_pair(_pair(tmp_path))
    md = cv.render_report(pair)
    for row in ("变量取值", "最大单帧 RMSE", "最大绝对误差", "综合面积",
                "完整任务时延", "单任务能耗"):
        assert row in md
    assert "cv.single_variable" in md and "PASS" in md
