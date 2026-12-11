"""Offline tests for the Hammer synthesis runner (no ssh, no EDA)."""

from __future__ import annotations

import json

import pytest

from goalhammer.synth import SynthError, load_plan, parse_synth_stat

STAT = """\
14. Printing statistics.

=== counter ===

   Number of wires:                 12
   Number of cells:                 22
     sky130_fd_sc_hd__a31oi_1       2
     $_DFFE_PN0P_                   8

   Area for cell type $_DFFE_PN0P_ is unknown!

   Chip area for module '\\counter': 92.588800
"""


def _plan(tmp_path, **over):
    (tmp_path / "src.sv").write_text("module m; endmodule\n", encoding="utf-8")
    raw = {
        "name": "unit",
        "local_root": str(tmp_path),
        "remote_root": "/root/gh-unit",
        "top": "m",
        "files": ["src.sv"],
    }
    raw.update(over)
    p = tmp_path / "plan.json"
    p.write_text(json.dumps(raw), encoding="utf-8")
    return p


def test_parse_synth_stat_reads_area_and_cells():
    m = parse_synth_stat(STAT)
    assert m["area_um2"] == pytest.approx(92.5888)
    assert m["cells"] == 22
    assert m["area_unknown_cells"] == ["$_DFFE_PN0P_"]


def test_parse_synth_stat_without_numbers():
    m = parse_synth_stat("nothing here\n")
    assert m["area_um2"] is None and m["cells"] is None


def test_load_plan_defaults(tmp_path):
    plan = load_plan(_plan(tmp_path))
    assert plan.remote_dir == "/root/gh-unit/unit"
    assert plan.activity == "synthesis"
    assert plan.clock_period == "10ns"
    assert plan.corner_name == "tt_025C_1v80"


def test_load_plan_missing_required_field(tmp_path):
    with pytest.raises(SynthError, match="top"):
        load_plan(_plan(tmp_path, top=""))


def test_load_plan_missing_source_file(tmp_path):
    p = _plan(tmp_path)
    (tmp_path / "src.sv").unlink()
    with pytest.raises(SynthError, match="input file not found"):
        load_plan(p)
