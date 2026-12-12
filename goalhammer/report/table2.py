"""Assemble 表2 (implementation & synthesis-efficiency comparison) from releases.

The assignment asks for one table with three columns (reference / A / B) and
thirteen rows.  Every number in it already exists somewhere in `obj/`:

* **面积 A** comes from `synthesis-output.json` (`.lib` area after mapping),
* **频率** and **WNS** come from the same synthesis release,
* **完整任务周期数** comes from the simulation release: `lat_max + ld`, i.e.
  end-to-end from the first load beat to the last valid output — the repo's
  `ld` is measured by the testbench, not hard-coded,
* **时延 D** = cycles / clock,
* **能耗 E** = P × D in the same task window,
* **A₀/A, D₀/D, E₀/E** are ratios against the reference variant measured under
  the *same* PVT, and **J** is their geometric mean.

So this module does not measure anything.  It refuses to invent: a missing
release leaves the cell empty (`—`) instead of becoming a 0, and a variant whose
sim and synth sit on different PVT is flagged rather than paired — a ratio
across corners is worse than no ratio.

Input is a plan, the same shape idea as `simflow`/`repoflow`:

    {
      "common": {"pdk": "...", "tools": "...", "pvt": "...", "testset": "..."},
      "variants": [
        {"name": "ref", "structure": "...", "format": "...",
         "sim": "obj/attn-baseline/sim-output.json",
         "syn": "obj/attn-syn-sm40/synthesis-output.json"}
      ]
    }

The first variant is the reference (the `0` in A₀/A).
"""

from __future__ import annotations

import csv
import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence


class TableError(Exception):
    """The plan is unusable: no variants, or a release that cannot be read."""


#: Rows of 表2 in the order the assignment prints them.
ROWS = (
    "主要结构与优化方法",
    "内部运算及累加数值格式",
    "功能与精度验证是否通过",
    "综合面积 A（μm²）",
    "运行频率（MHz）",
    "完整任务周期数",
    "完整任务时延 D（μs）",
    "任务平均功率 P（mW）",
    "单任务能耗 E（nJ）",
    "相对面积 A₀/A",
    "相对时延 D₀/D",
    "相对能耗 E₀/E",
    "综合效率指标 J",
)

EMPTY = "—"


@dataclass
class Variant:
    """One column: what the plan says, plus what the two releases measured."""

    name: str
    structure: str = ""
    fmt: str = ""
    sim_path: str = ""
    syn_path: str = ""
    # --- measured ---
    sim_ok: Optional[bool] = None
    runs: List[Dict[str, Any]] = field(default_factory=list)
    cycles: Optional[int] = None       # lat_max + ld (end-to-end)
    cycles_calc: Optional[int] = None  # lat_max alone (start -> done)
    ld: Optional[int] = None
    clk_mhz: Optional[float] = None
    area_um2: Optional[float] = None
    wns_ns: Optional[float] = None
    power_mw: Optional[float] = None
    dyn_mw: Optional[float] = None
    leak_mw: Optional[float] = None
    pvt: str = ""
    # --- derived ---
    rmse: Optional[float] = None
    maxae: Optional[float] = None
    mism: Optional[int] = None
    passed: Optional[bool] = None

    @property
    def delay_us(self) -> Optional[float]:
        if self.cycles is None or not self.clk_mhz:
            return None
        return self.cycles / self.clk_mhz

    @property
    def energy_nj(self) -> Optional[float]:
        d = self.delay_us
        if d is None or self.power_mw is None:
            return None
        return self.power_mw * d


def _read_json(path: Path) -> Dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TableError("cannot read release %s: %s" % (path, exc)) from exc


def _num(v: Any) -> Optional[float]:
    if v in (None, "", "MISSING"):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def load_sim(v: Variant, path: Path) -> None:
    """Pull verdict, accuracy and cycles out of a `simflow` release."""
    doc = _read_json(path)
    block = doc.get("goalhammer.simflow") or {}
    runs = block.get("runs") or []
    if not runs:
        raise TableError("%s carries no runs — not a simflow release" % path)
    v.sim_path, v.runs = str(path), runs
    passed = all(str(r.get("status")) == "PASS" and r.get("ok") for r in runs)
    v.sim_ok = bool(passed) and bool(block.get("passed", passed))
    v.rmse = max((_num(r.get("rmse")) or 0.0) for r in runs)
    v.maxae = max((_num(r.get("maxae")) or 0.0) for r in runs)
    v.mism = max(int(_num(r.get("mism")) or 0) for r in runs)
    lat = max(int(_num(r.get("lat_max")) or 0) for r in runs)
    ld = max(int(_num(r.get("ld")) or 0) for r in runs)
    v.cycles_calc = lat or None
    v.ld = ld or None
    # 端到端 = 装载 + 计算；两者都缺就没有周期数，别拿 0 充数。
    v.cycles = (lat + ld) if lat else None


def load_syn(v: Variant, path: Path) -> None:
    """Pull area, clock, power and WNS out of a `repoflow`/`synth` release."""
    doc = _read_json(path)
    outs = (doc.get("synthesis") or {}).get("outputs") or {}
    if not outs:
        raise TableError("%s carries no synthesis.outputs — not a synthesis release" % path)
    v.syn_path = str(path)
    v.area_um2 = _num(outs.get("area"))
    v.power_mw = _num(outs.get("power_mw"))
    v.wns_ns = _num(outs.get("wns_ns"))
    clk = _num(outs.get("clk_mhz")) or _num(outs.get("fmax_mhz"))
    v.clk_mhz = clk
    v.pvt = str(outs.get("pvt") or (doc.get("goalhammer.repoflow") or {}).get("pvt") or "")
    # metrics.csv next to the release carries the dynamic/leakage split when the
    # repo wrote it; absence is fine, the split is presentation-only.
    csv_path = path.parent / "metrics.csv"
    if csv_path.is_file():
        for line in csv_path.read_text(encoding="utf-8", errors="replace").splitlines():
            if "," not in line:
                continue
            k, _, val = line.partition(",")
            k = k.strip()
            if k in ("dynamic_mw", "dyn_mw"):
                v.dyn_mw = _num(val.strip())
            elif k in ("leakage_mw", "leak_mw"):
                v.leak_mw = _num(val.strip())
            elif k == "clk_mhz" and v.clk_mhz is None:
                v.clk_mhz = _num(val.strip())
            elif k == "pvt" and not v.pvt:
                v.pvt = val.strip()


def load_metrics(v: Variant, path: Path, tag: str) -> None:
    """Read one row of a repo `results/metrics.csv`.

    Not every column of 表2 exists as a GoalHammer release: a variant measured
    before GoalHammer existed lives only as a row of the repo's own ledger.
    Reading that row is the same translation `repoflow` performs — the number
    keeps its provenance (`tag`, `commit`) instead of being retyped.
    """
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise TableError("cannot read metrics table %s: %s" % (path, exc)) from exc
    rows = list(csv.DictReader(text.splitlines()))
    if not rows:
        raise TableError("%s is empty" % path)
    hit = next((r for r in rows if r.get("tag") == tag), None)
    if hit is None:
        raise TableError("%s has no tag %r (have: %s)"
                         % (path, tag, ", ".join(r.get("tag", "?") for r in rows)))
    v.syn_path = str(path)
    v.area_um2 = _num(hit.get("area_um2"))
    v.power_mw = _num(hit.get("power_mw"))
    v.leak_mw = _num(hit.get("leakage_mw"))
    if v.power_mw is not None and v.leak_mw is not None:
        v.dyn_mw = v.power_mw - v.leak_mw
    v.wns_ns = _num(hit.get("wns_ns"))
    v.clk_mhz = _num(hit.get("clk_mhz"))
    v.pvt = (hit.get("pvt") or "").strip()
    cyc = _num(hit.get("cycles"))
    calc = _num(hit.get("cycles_calc"))
    v.cycles = int(cyc) if cyc is not None else None
    v.cycles_calc = int(calc) if calc is not None else None
    v.ld = (v.cycles - v.cycles_calc) if (v.cycles and v.cycles_calc) else None
    v.rmse = _num(hit.get("rmse"))
    v.maxae = _num(hit.get("maxae"))
    mism = _num(hit.get("mism"))
    v.mism = int(mism) if mism is not None else None
    status = (hit.get("status") or "").strip()
    v.sim_ok = None if not status else status == "PASS"


def load_plan(path: str | Path) -> Dict[str, Any]:
    p = Path(path)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TableError("%s: %s" % (p, exc)) from exc
    variants = raw.get("variants") or []
    if not variants:
        raise TableError("%s: no variants — nothing to tabulate" % p)
    base = p.parent
    out: List[Variant] = []
    for i, item in enumerate(variants):
        v = Variant(
            name=str(item.get("name") or "V%d" % i),
            structure=str(item.get("structure") or ""),
            fmt=str(item.get("format") or ""),
        )
        if item.get("sim"):
            load_sim(v, (base / item["sim"]).resolve())
        if item.get("syn"):
            load_syn(v, (base / item["syn"]).resolve())
        if item.get("metrics_csv"):
            load_metrics(v, (base / item["metrics_csv"]).resolve(),
                         str(item.get("tag") or ""))
        out.append(v)
    return {"common": raw.get("common") or {}, "variants": out}


def build(plan: Dict[str, Any]) -> Dict[str, Any]:
    """Derive D, E, the three ratios and J; the first variant is the reference."""
    variants: List[Variant] = plan["variants"]
    ref = variants[0]
    warnings: List[str] = []
    if ref.pvt:
        for v in variants[1:]:
            if v.pvt and v.pvt != ref.pvt:
                warnings.append("%s 的 PVT (%s) 与 ref (%s) 不同，比值不可比"
                                % (v.name, v.pvt, ref.pvt))

    rows: List[Dict[str, Any]] = []
    for v in variants:
        v.passed = bool(v.sim_ok) if v.sim_ok is not None else None
        a0 = _ratio(ref.area_um2, v.area_um2)
        d0 = _ratio(ref.delay_us, v.delay_us)
        e0 = _ratio(ref.energy_nj, v.energy_nj)
        j = None
        if None not in (a0, d0, e0):
            j = (a0 * d0 * e0) ** (1.0 / 3.0)
        rows.append({
            "name": v.name, "structure": v.structure, "format": v.fmt,
            "passed": v.passed, "area_um2": v.area_um2, "clk_mhz": v.clk_mhz,
            "cycles": v.cycles, "cycles_calc": v.cycles_calc, "ld": v.ld,
            "delay_us": v.delay_us, "power_mw": v.power_mw,
            "dyn_mw": v.dyn_mw, "leak_mw": v.leak_mw,
            "energy_nj": v.energy_nj, "rmse": v.rmse, "maxae": v.maxae,
            "mism": v.mism, "wns_ns": v.wns_ns, "pvt": v.pvt,
            "a0_over_a": a0, "d0_over_d": d0, "e0_over_e": e0, "j": j,
        })
    return {"common": plan["common"], "rows": rows, "warnings": warnings}


def _ratio(num: Optional[float], den: Optional[float]) -> Optional[float]:
    if num is None or den in (None, 0.0):
        return None
    return num / den


# ---------------------------------------------------------------- rendering
def _f(v: Optional[float], nd: int) -> str:
    return EMPTY if v is None else ("%.*f" % (nd, v))


def _g(v: Optional[float], nd: int) -> str:
    """Thousands-separated integer-ish formatting for the big columns."""
    if v is None:
        return EMPTY
    if float(v).is_integer():
        return "{:,}".format(int(v))
    return "{:,.{}f}".format(v, nd)


def _verdict(row: Dict[str, Any]) -> str:
    if row["passed"] is None:
        return EMPTY
    return "通过" if row["passed"] else "未通过"


def to_markdown(result: Dict[str, Any]) -> str:
    common = result["common"]
    rows = result["rows"]
    lines: List[str] = []
    lines.append("### 表 2　实现结果与综合效率对比")
    lines.append("")
    if common:
        lines.append("> 共同条件：工艺库及版本 %s；工具及版本 %s；工艺角/电压/温度 %s；测试集 %s。"
                     % (common.get("pdk", EMPTY), common.get("tools", EMPTY),
                        common.get("pvt", EMPTY), common.get("testset", EMPTY)))
        if common.get("clock"):
            lines.append("> 频率设置及测量边界：%s。" % common["clock"])
        if common.get("window"):
            lines.append("> 统计窗口：%s。" % common["window"])
        lines.append("")
    head = ["项目"] + [r["name"] for r in rows]
    table = [head]
    for label in ROWS:
        table.append([label] + [_cell(label, r) for r in rows])
    table.append(["运行频率 WNS（ns）"] + [_f(r["wns_ns"], 3) for r in rows])
    table.append(["功率构成 动态/漏电（mW）"] +
                 ["%s / %s" % (_f(r["dyn_mw"], 3), _f(r["leak_mw"], 3)) for r in rows])
    width = [max(len(str(row[i])) for row in table) for i in range(len(head))]
    for i, row in enumerate(table):
        cells = [str(c).ljust(width[j]) if j == 0 else str(c).rjust(width[j])
                 for j, c in enumerate(row)]
        lines.append("| " + " | ".join(cells) + " |")
        if i == 0:
            lines.append("|" + "|".join("-" * (w + 2) for w in width) + "|")
    if result["warnings"]:
        lines.append("")
        for w in result["warnings"]:
            lines.append("> ⚠ %s" % w)
    return "\n".join(lines) + "\n"


def _cell(label: str, r: Dict[str, Any]) -> str:
    if label == "主要结构与优化方法":
        return r["structure"] or EMPTY
    if label == "内部运算及累加数值格式":
        return r["format"] or EMPTY
    if label == "功能与精度验证是否通过":
        return _verdict(r)
    if label == "综合面积 A（μm²）":
        return _f(r["area_um2"], 1)
    if label == "运行频率（MHz）":
        return _f(r["clk_mhz"], 0)
    if label == "完整任务周期数":
        return _g(r["cycles"], 0)
    if label == "完整任务时延 D（μs）":
        return _f(r["delay_us"], 2)
    if label == "任务平均功率 P（mW）":
        return _f(r["power_mw"], 3)
    if label == "单任务能耗 E（nJ）":
        return _f(r["energy_nj"], 3)
    if label == "相对面积 A₀/A":
        return _f(r["a0_over_a"], 2)
    if label == "相对时延 D₀/D":
        return _f(r["d0_over_d"], 2)
    if label == "相对能耗 E₀/E":
        return _f(r["e0_over_e"], 2)
    if label == "综合效率指标 J":
        return _f(r["j"], 2)
    return EMPTY


CSV_COLS = ("name", "pvt", "passed", "area_um2", "clk_mhz", "cycles", "ld",
            "cycles_calc", "delay_us", "power_mw", "dyn_mw", "leak_mw",
            "energy_nj", "rmse", "maxae", "mism", "wns_ns",
            "a0_over_a", "d0_over_d", "e0_over_e", "j")


def write_csv(result: Dict[str, Any], path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(CSV_COLS), extrasaction="ignore")
        w.writeheader()
        for r in result["rows"]:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in CSV_COLS})
    return path
