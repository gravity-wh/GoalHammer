"""表2 assembly: joins sim + synthesis releases, never invents a number.

The assertions are about the arithmetic the report depends on (end-to-end
cycles = lat + ld, E = P·D, ratios against the reference PVT, J = geometric
mean) and about the failure mode that matters: a missing release must leave an
empty cell, not a zero.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from goalhammer.report import table2


def _sim(path: Path, *, lat: int = 9665, ld: int = 768, status: str = "PASS",
         rmse: float = 0.00019, maxae: float = 0.00061, mism: int = 0) -> Path:
    doc = {
        "goalhammer.simflow": {
            "passed": True,
            "runs": [
                {"name": "random", "status": status, "ok": True, "lat_max": lat,
                 "ld": ld, "rmse": rmse, "maxae": maxae, "mism": mism},
                {"name": "zero", "status": status, "ok": True, "lat_max": lat,
                 "ld": ld, "rmse": rmse / 2, "maxae": maxae / 2, "mism": mism},
            ],
        }
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def _syn(path: Path, *, area: float = 171005.0, power: float = 40.5459,
         clk: float = 100.0, wns: float = 0.0, pvt: str = "TT_25C_1V10") -> Path:
    doc = {"synthesis": {"outputs": {"area": area, "power_mw": power,
                                     "fmax_mhz": clk, "wns_ns": wns}},
           "goalhammer.repoflow": {}}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc), encoding="utf-8")
    path.parent.joinpath("metrics.csv").write_text(
        "pvt,%s\nclk_mhz,%s\ndynamic_mw,40.53\nleakage_mw,0.0147\n" % (pvt, clk),
        encoding="utf-8")
    return path


def _plan(tmp: Path, variants) -> Path:
    p = tmp / "plan.json"
    p.write_text(json.dumps({"common": {"pvt": "TT_25C_1V10"}, "variants": variants}),
                 encoding="utf-8")
    return p


def test_end_to_end_cycles_and_energy(tmp_path: Path):
    ref = {"name": "ref",
           "sim": str(_sim(tmp_path / "ref-sim.json")),
           "syn": str(_syn(tmp_path / "ref" / "synthesis-output.json"))}
    result = table2.build(table2.load_plan(_plan(tmp_path, [ref])))
    row = result["rows"][0]
    assert row["cycles"] == 9665 + 768          # 端到端，含装载
    assert row["cycles_calc"] == 9665           # 纯计算
    assert row["delay_us"] == pytest.approx(104.33)
    assert row["energy_nj"] == pytest.approx(40.5459 * 104.33, rel=1e-6)
    assert row["passed"] is True


def test_ratios_and_geometric_mean_j(tmp_path: Path):
    ref = {"name": "ref",
           "sim": str(_sim(tmp_path / "ref-sim.json")),
           "syn": str(_syn(tmp_path / "ref" / "synthesis-output.json"))}
    opt = {"name": "opt",
           "sim": str(_sim(tmp_path / "opt-sim.json", lat=1423)),
           "syn": str(_syn(tmp_path / "opt" / "synthesis-output.json",
                           area=73296.9, power=16.096))}
    result = table2.build(table2.load_plan(_plan(tmp_path, [ref, opt])))
    r = result["rows"][1]
    assert r["cycles"] == 1423 + 768
    assert r["a0_over_a"] == pytest.approx(171005.0 / 73296.9, rel=1e-9)
    assert r["d0_over_d"] == pytest.approx(10433 / 2191, rel=1e-9)
    expect_e0 = (40.5459 * 104.33) / (16.096 * 21.91)
    assert r["e0_over_e"] == pytest.approx(expect_e0, rel=1e-6)
    assert r["j"] == pytest.approx((r["a0_over_a"] * r["d0_over_d"] * r["e0_over_e"]) ** (1 / 3), rel=1e-9)
    assert result["rows"][0]["j"] == pytest.approx(1.0)


def test_missing_synthesis_leaves_empty_not_zero(tmp_path: Path):
    ref = {"name": "ref", "sim": str(_sim(tmp_path / "ref-sim.json"))}
    result = table2.build(table2.load_plan(_plan(tmp_path, [ref])))
    row = result["rows"][0]
    assert row["area_um2"] is None and row["power_mw"] is None
    assert row["energy_nj"] is None
    md = table2.to_markdown(result)
    assert "—" in md


def test_failing_sim_is_reported_not_hidden(tmp_path: Path):
    ref = {"name": "ref",
           "sim": str(_sim(tmp_path / "ref-sim.json", status="FAIL")),
           "syn": str(_syn(tmp_path / "ref" / "synthesis-output.json"))}
    result = table2.build(table2.load_plan(_plan(tmp_path, [ref])))
    assert result["rows"][0]["passed"] is False
    assert "未通过" in table2.to_markdown(result)


def test_pvt_mismatch_is_flagged(tmp_path: Path):
    ref = {"name": "ref",
           "sim": str(_sim(tmp_path / "ref-sim.json")),
           "syn": str(_syn(tmp_path / "ref" / "synthesis-output.json"))}
    odd = {"name": "ss",
           "sim": str(_sim(tmp_path / "ss-sim.json")),
           "syn": str(_syn(tmp_path / "ss" / "synthesis-output.json", pvt="SS_125C_0V99"))}
    result = table2.build(table2.load_plan(_plan(tmp_path, [ref, odd])))
    assert result["warnings"] and "PVT" in result["warnings"][0]
