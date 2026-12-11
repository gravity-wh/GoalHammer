"""Offline tests for the plan-driven sim flow (no ssh, no EDA)."""

from __future__ import annotations

import json

import pytest

from goalhammer.simflow import PlanError, load_plan, parse_summary

SUMMARY = (
    "[tb] junk before\n"
    "[SUMMARY] cat=random tasks=2 pass=2 fail=0 lat_min=9665 lat_avg=9665 "
    "lat_max=9665 ld=768 rmse=0.000127 maxae=0.000521 mism=0 status=PASS\n"
    "[SUMMARY] cat=zero tasks=2 pass=1 fail=1 lat_min=1 lat_avg=2 lat_max=3 "
    "ld=768 rmse=1.5 maxae=2.5 mism=7 status=FAIL\n"
)


def _plan(tmp_path, **over):
    (tmp_path / "rtl").mkdir()
    (tmp_path / "rtl" / "filelist.f").write_text("rtl/top.sv\n", encoding="utf-8")
    raw = {
        "name": "unit",
        "local_root": str(tmp_path),
        "remote_root": "/root/gh-unit",
        "top": "tb_unit",
        "filelist": "rtl/filelist.f",
        "runs": [{"name": "one", "plusargs": ["+CAT=random"]}],
    }
    raw.update(over)
    p = tmp_path / "plan.json"
    p.write_text(json.dumps(raw), encoding="utf-8")
    return p


def test_parse_summary_takes_the_last_line():
    kv = parse_summary(SUMMARY)
    assert kv["cat"] == "zero"
    assert kv["status"] == "FAIL"
    assert kv["mism"] == "7"
    assert kv["rmse"] == "1.5"


def test_parse_summary_ignores_prose_and_missing_lines():
    assert parse_summary("no summary here\n") == {}
    assert parse_summary("") == {}


def test_load_plan_resolves_fields(tmp_path):
    plan = load_plan(_plan(tmp_path, defines=["DUT=top_ref", 'DUT_NAME="top_ref"'],
                           fsdb_hier="tb_unit",
                           wave={"name": "w", "plusargs": ["+N=1"]}))
    assert plan.remote_dir == "/root/gh-unit/runs/unit"
    assert plan.defines[1] == 'DUT_NAME="top_ref"'
    assert plan.wave is not None and plan.wave.name == "w"
    assert plan.expect == "status=PASS"


def test_wave_without_hierarchy_is_rejected(tmp_path):
    with pytest.raises(PlanError, match="fsdb_hier"):
        load_plan(_plan(tmp_path, wave={"name": "w"}))


def test_missing_required_field_is_rejected(tmp_path):
    with pytest.raises(PlanError, match="remote_root"):
        load_plan(_plan(tmp_path, remote_root=""))


def test_missing_filelist_is_rejected(tmp_path):
    p = _plan(tmp_path)
    (tmp_path / "rtl" / "filelist.f").unlink()
    with pytest.raises(PlanError, match="filelist"):
        load_plan(p)


def test_no_runs_and_no_wave_is_rejected(tmp_path):
    with pytest.raises(PlanError, match="nothing to execute"):
        load_plan(_plan(tmp_path, runs=[]))
