"""Offline tests for the repo-flow runner (no ssh, no EDA)."""

from __future__ import annotations

import json
import tarfile
import io

import pytest

from goalhammer.repoflow import RepoFlowError, _local_hashes, _num, _outputs, _tar_sync, load_plan


def _tree(tmp_path):
    (tmp_path / "Makefile").write_text("syn:\n\techo hi\n", encoding="utf-8")
    (tmp_path / "flow" / "synth").mkdir(parents=True)
    (tmp_path / "flow" / "synth" / "syn.tcl").write_text("puts ok\n", encoding="utf-8")
    (tmp_path / "rtl" / "ref").mkdir(parents=True)
    (tmp_path / "rtl" / "ref" / "top_ref.sv").write_text("module top_ref; endmodule\n",
                                                        encoding="utf-8")
    return tmp_path


def _plan(tmp_path, **over):
    raw = {
        "name": "unit",
        "local_root": str(_tree(tmp_path)),
        "remote_root": "/root/x",
        "workdir": "hw",
        "target": "syn",
        "run_dir": "runs/t/syn",
        "sync": ["Makefile", "flow", "rtl/ref"],
        "make": {"vars": {"VARIANT": "ref"}},
    }
    raw.update(over)
    p = tmp_path / "plan.json"
    p.write_text(json.dumps(raw), encoding="utf-8")
    return load_plan(p)


def test_plan_resolves_remote_paths(tmp_path):
    plan = _plan(tmp_path)
    assert plan.remote_work == "/root/x/hw"
    assert plan.remote_run == "/root/x/hw/runs/t/syn"
    assert plan.make_vars == {"VARIANT": "ref"}


def test_plan_requires_sync_list(tmp_path):
    # Running against an unverified tree is exactly what this check prevents.
    with pytest.raises(RepoFlowError, match="sync"):
        _plan(tmp_path, sync=[])


def test_plan_requires_remote_run_dir(tmp_path):
    with pytest.raises(RepoFlowError, match="run_dir"):
        _plan(tmp_path, run_dir="")


def test_plan_rejects_missing_sync_entry(tmp_path):
    with pytest.raises(RepoFlowError, match="not found locally"):
        _plan(tmp_path, sync=["Makefile", "no/such/dir"])


def test_tar_preserves_repo_relative_names(tmp_path):
    plan = _plan(tmp_path)
    data = _tar_sync(plan)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        names = sorted(tar.getnames())
    # Directory entries add a trailing slash; files must keep their repo path.
    files = [n for n in names if not n.endswith("/")]
    assert files == ["Makefile", "flow/synth/syn.tcl", "rtl/ref/top_ref.sv"]


def test_local_hashes_cover_every_file_under_dirs(tmp_path):
    plan = _plan(tmp_path)
    h = _local_hashes(plan)
    assert set(h) == {"Makefile", "flow/synth/syn.tcl", "rtl/ref/top_ref.sv"}
    assert all(len(v) == 40 for v in h.values())


def test_num_keeps_missing_distinct_from_zero():
    # A MISSING metric must never become 0: 0 area would pass a "non-zero area"
    # check and poison the PPA table with a fabricated number.
    assert _num("MISSING") is None
    assert _num("") is None
    assert _num("0") == 0
    assert _num("92.5") == 92.5
    assert _num("22") == 22
    assert _num("TT_25C_1V10") == "TT_25C_1V10"


def test_outputs_translate_metrics_to_hammer_keys():
    metrics = {"values": {
        "area_um2": 1234.5, "cells": 42, "regs": 8, "wns_ns": -0.12,
        "tns_ns": -1.4, "power_mw": 3.2, "fmax_mhz": 90.0,
        "pvt": "TT_25C_1V10", "top": "top_ref",
        "_netlist": "/root/x/hw/runs/t/syn/netlist.v",
        "_sdc": "/root/x/hw/runs/t/syn/netlist.sdc",
    }}
    outs = _outputs(metrics)
    assert outs["area"] == 1234.5
    assert outs["cells"] == 42
    assert outs["registers"] == 8
    assert outs["wns_ns"] == -0.12
    assert outs["output_files"] == ["/root/x/hw/runs/t/syn/netlist.v"]
    assert outs["output_sdc"] == "/root/x/hw/runs/t/syn/netlist.sdc"
    # Run-level bookkeeping must not leak into the release's outputs.
    assert "pvt" not in outs and "top" not in outs


def test_outputs_drop_missing_values_instead_of_zeroing_them():
    outs = _outputs({"values": {"area_um2": None, "cells": "MISSING", "area": 0}})
    assert "area" not in outs and "cells" not in outs
