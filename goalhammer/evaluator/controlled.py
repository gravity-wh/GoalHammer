"""Controlled-variable gates: prove the pair first, then pick the next knob.

表3 asks for one A/B comparison in which **only one thing changed**.  That is a
weak-looking requirement and the hardest one to satisfy honestly, because every
number that matters here is a *ratio*: a pair measured with two different
libraries, two different clocks, or a structure change smuggled in beside the
width change produces a delta that means nothing — and it still looks fine on
the page.

So this module is split in two halves that never mix:

**Half 1 — gates (yes/no, no advice).**  Given two arms and the knob that is
claimed to differ, prove or refuse:

* ``cv.identity``      — PDK, tools, corner, clock, testset, seed, top are equal
  on both sides, and the *declared* conditions match what the releases actually
  say (a plan that claims `tt` while the synthesis `metrics.csv` says `ss` is a
  refused pair, not a typo to fix silently);
* ``cv.single_variable`` — the symmetric difference of the two variable maps is
  exactly the declared knob.  Two changes = two experiments, not one;
* ``cv.functional``    — both arms PASS with zero bit mismatches;
* ``cv.accuracy``      — both inside the assignment limits *and* the surviving
  arm keeps a margin guard (default 1.5×).  A step that lands 3% under the limit
  is a legal result and a bad next experiment, because the following step has
  nowhere to go;
* ``cv.timing``        — the same clock, WNS ≥ 0 on both sides.  Trading timing
  closure for area is not an efficiency gain, it is a different design point;
* ``cv.pareto``        — the new arm is not dominated (no metric worse than
  tolerance, at least one better).

**Half 2 — guidance (ranked, with the evidence attached).**  The gates only say
whether the last step was legal.  What the agent needs next is *which knob to
move*, and that question is answered from the reference's own metric vector, not
from taste:

1. *which constraint is actually binding* — accuracy margin, register share,
   compute-vs-load split, timing slack.  On this design the accuracy rows have
   ~300× margin while 44% of the cells are flip-flops, so the binding constraint
   is area and the resource is "precision", not "accuracy";
2. *what each knob has actually bought so far* — elasticity per knob unit taken
   from measured pairs only;
3. *what could be moved next* — a queue where each entry carries its evidence
   tag (``measured`` / ``modeled`` / ``none``) and its **preconditions** (the
   vector set for a new numeric format has to exist before the arm can even
   run).  An entry with no evidence is not hidden; it is marked as the one
   experiment that must be run to learn anything.

Nothing here guesses a number into the table.  An unmeasured cell is ``—``, and
a proposal that has never been run says so.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from goalhammer.report.table2 import Variant, load_metrics, load_sim, load_syn

EMPTY = "—"

#: Assignment limits (题目 §2.4) and the margin we insist on keeping after a
#: step, so the *next* step still has room to spend precision.
DEFAULT_LIMITS = {"rmse": 0.06, "maxae": 0.20, "margin": 1.5}

#: Metrics where "worse" is unambiguous; used by the dominance gate.
_PARETO_KEYS = ("area_um2", "delay_us", "energy_nj")


class ControlledError(Exception):
    """The pair cannot be evaluated: missing arm, unreadable release, bad plan."""


# --------------------------------------------------------------------- model
@dataclass
class Arm:
    """One side of the pair: declared variables + measured metric vector."""

    label: str
    variables: Dict[str, str] = field(default_factory=dict)
    sim_path: str = ""
    syn_path: str = ""
    # measured
    passed: Optional[bool] = None
    rmse: Optional[float] = None
    maxae: Optional[float] = None
    mism: Optional[int] = None
    area_um2: Optional[float] = None
    cells: Optional[int] = None
    regs: Optional[int] = None
    clk_mhz: Optional[float] = None
    cycles: Optional[int] = None
    ld: Optional[int] = None
    power_mw: Optional[float] = None
    wns_ns: Optional[float] = None
    pvt: str = ""

    @property
    def delay_us(self) -> Optional[float]:
        if self.cycles is None or not self.clk_mhz:
            return None
        return self.cycles / self.clk_mhz

    @property
    def energy_nj(self) -> Optional[float]:
        d = self.delay_us
        return None if (d is None or self.power_mw is None) else self.power_mw * d

    @property
    def reg_share(self) -> Optional[float]:
        if not self.cells or self.regs is None:
            return None
        return self.regs / float(self.cells)

    @property
    def compute_share(self) -> Optional[float]:
        if not self.cycles:
            return None
        return (self.cycles - (self.ld or 0)) / float(self.cycles)

    @property
    def rmse_margin(self) -> Optional[float]:
        return None if not self.rmse else DEFAULT_LIMITS["rmse"] / self.rmse

    @property
    def maxae_margin(self) -> Optional[float]:
        return None if not self.maxae else DEFAULT_LIMITS["maxae"] / self.maxae


@dataclass
class Gate:
    name: str
    ok: bool
    detail: str


def load_arm(item: Dict[str, Any], base: Path) -> Arm:
    arm = Arm(label=str(item.get("label") or item.get("name") or "arm"),
              variables={str(k): str(v) for k, v in (item.get("variables") or {}).items()})
    if item.get("sim"):
        v = Variant(name=arm.label)
        load_sim(v, (base / item["sim"]).resolve())
        arm.sim_path = str((base / item["sim"]).resolve())
        arm.passed, arm.rmse, arm.maxae, arm.mism = v.sim_ok, v.rmse, v.maxae, v.mism
        arm.cycles, arm.ld, arm.clk_mhz = v.cycles, v.ld, v.clk_mhz
    if item.get("syn"):
        v = Variant(name=arm.label)
        path = (base / item["syn"]).resolve()
        load_syn(v, path)
        arm.syn_path = str(path)
        arm.area_um2, arm.power_mw, arm.wns_ns = v.area_um2, v.power_mw, v.wns_ns
        arm.clk_mhz = v.clk_mhz or arm.clk_mhz
        arm.pvt = arm.pvt or v.pvt
        outs = (json.loads(path.read_text(encoding="utf-8")).get("synthesis") or {}).get("outputs") or {}
        arm.cells = int(outs["cells"]) if outs.get("cells") else None
        arm.regs = int(outs["registers"]) if outs.get("registers") else None
    if item.get("metrics_csv"):
        v = Variant(name=arm.label)
        path = (base / item["metrics_csv"]).resolve()
        load_metrics(v, path, str(item.get("tag") or ""))
        arm.syn_path = arm.syn_path or str(path)
        arm.passed, arm.rmse, arm.maxae, arm.mism = v.sim_ok, v.rmse, v.maxae, v.mism
        arm.area_um2, arm.power_mw, arm.wns_ns = v.area_um2, v.power_mw, v.wns_ns
        arm.clk_mhz, arm.cycles, arm.ld = v.clk_mhz, v.cycles, v.ld
        arm.pvt = arm.pvt or v.pvt
    # cells/regs come from the synthesis release when it carries them
    if arm.regs is None and item.get("metrics_csv"):
        arm.cells, arm.regs = _cells_regs_csv((base / item["metrics_csv"]).resolve(),
                                             str(item.get("tag") or ""))
    if not arm.sim_path and not arm.syn_path:
        raise ControlledError("arm %r has neither sim nor syn release" % arm.label)
    return arm


def _cells_regs_csv(path: Path, tag: str):
    """`cells` / `regs` live only in the repo ledger, not in the IR release."""
    import csv as _csv
    try:
        rows = list(_csv.DictReader(path.read_text(encoding="utf-8").splitlines()))
    except OSError:
        return None, None
    hit = next((r for r in rows if r.get("tag") == tag), None)
    if not hit:
        return None, None
    def as_int(k):
        try:
            return int(float(hit.get(k)))
        except (TypeError, ValueError, KeyError):
            return None
    return as_int("cells"), as_int("regs")


def load_pair(path: str | Path) -> Dict[str, Any]:
    p = Path(path)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ControlledError("%s: %s" % (p, exc)) from exc
    for k in ("before", "after", "changed"):
        if not raw.get(k):
            raise ControlledError("%s: missing %r" % (p, k))
    base = p.parent
    return {
        "name": raw.get("name") or p.stem,
        "changed": str(raw["changed"]),
        "conditions": {str(k): str(v) for k, v in (raw.get("conditions") or {}).items()},
        "limits": {**DEFAULT_LIMITS, **(raw.get("limits") or {})},
        "unit": str(raw.get("unit") or ""),
        "before": load_arm(raw["before"], base),
        "after": load_arm(raw["after"], base),
        "repo_root": Path(raw["repo_root"]).expanduser() if raw.get("repo_root") else None,
        "next_candidates": raw.get("next") or [],
    }


# --------------------------------------------------------------------- gates
def gate_identity(pair: Dict[str, Any]) -> Gate:
    """Declared common conditions must be equal *and* match the releases."""
    before: Arm = pair["before"]
    after: Arm = pair["after"]
    problems: List[str] = []
    for key, want in pair["conditions"].items():
        for arm in (before, after):
            got = arm.variables.get(key)
            if got is None:
                continue
            if str(got) != str(want):
                problems.append("%s: 声明 %s=%s，实际 %s" % (arm.label, key, want, got))
    # measured cross-check: pvt / clock must agree with the declared conditions
    if before.pvt and after.pvt and before.pvt != after.pvt:
        problems.append("PVT 不同：%s vs %s" % (before.pvt, after.pvt))
    if pair["conditions"].get("pvt") and before.pvt and before.pvt != pair["conditions"]["pvt"]:
        problems.append("发布物 PVT %s ≠ 声明 %s" % (before.pvt, pair["conditions"]["pvt"]))
    if before.clk_mhz and after.clk_mhz and before.clk_mhz != after.clk_mhz:
        problems.append("频率不同：%s vs %s MHz" % (before.clk_mhz, after.clk_mhz))
    ok = not problems
    return Gate("cv.identity", ok,
                "共同条件一致" if ok else "；".join(problems))


def gate_single_variable(pair: Dict[str, Any]) -> Gate:
    """Exactly one declared key may differ, and it must be the claimed one."""
    before: Arm = pair["before"]
    after: Arm = pair["after"]
    keys = set(before.variables) | set(after.variables)
    diff = sorted(k for k in keys if before.variables.get(k) != after.variables.get(k))
    want = pair["changed"]
    if diff == [want]:
        return Gate("cv.single_variable", True,
                    "唯一变化：%s（%s → %s）" % (want, before.variables.get(want),
                                              after.variables.get(want)))
    if not diff:
        return Gate("cv.single_variable", False, "两侧变量完全相同，不构成对照")
    if want not in diff:
        return Gate("cv.single_variable", False,
                    "声明的变量 %s 实际没变，变的是 %s" % (want, ", ".join(diff)))
    return Gate("cv.single_variable", False,
                "同时改了 %d 个变量（%s），这不是单变量对照" % (len(diff), ", ".join(diff)))


def gate_functional(pair: Dict[str, Any]) -> Gate:
    before: Arm = pair["before"]
    after: Arm = pair["after"]
    bad: List[str] = []
    for arm in (before, after):
        if arm.passed is False:
            bad.append("%s 仿真未通过" % arm.label)
        if arm.mism:
            bad.append("%s 逐位失配 %d" % (arm.label, arm.mism))
    ok = not bad
    return Gate("cv.functional", ok, "两臂 PASS 且逐位一致" if ok else "；".join(bad))


def gate_accuracy(pair: Dict[str, Any]) -> Gate:
    lim = pair["limits"]
    before: Arm = pair["before"]
    after: Arm = pair["after"]
    problems: List[str] = []
    for arm in (before, after):
        if arm.rmse is None or arm.maxae is None:
            problems.append("%s 缺精度数据" % arm.label)
            continue
        if arm.rmse > lim["rmse"]:
            problems.append("%s RMSE %.6f > %.3f" % (arm.label, arm.rmse, lim["rmse"]))
        if arm.maxae > lim["maxae"]:
            problems.append("%s max|e| %.6f > %.3f" % (arm.label, arm.maxae, lim["maxae"]))
    guard = lim["margin"]
    m_r, m_a = after.rmse_margin, after.maxae_margin
    if m_r is not None and m_r < guard:
        problems.append("调整后 RMSE 余量 %.2f× < 保护带 %.1f×，下一步没精度可花了" % (m_r, guard))
    if m_a is not None and m_a < guard:
        problems.append("调整后 max|e| 余量 %.2f× < 保护带 %.1f×，下一步没精度可花了" % (m_a, guard))
    ok = not problems
    detail = ("两臂均达标，调整后余量 RMSE %.0f× / max|e| %.0f×" % (m_r or 0, m_a or 0)
              if ok else "；".join(problems))
    return Gate("cv.accuracy", ok, detail)


def gate_timing(pair: Dict[str, Any]) -> Gate:
    problems = [("%s WNS %.3f ns < 0" % (a.label, a.wns_ns))
                for a in (pair["before"], pair["after"])
                if a.wns_ns is not None and a.wns_ns < 0]
    ok = not problems
    return Gate("cv.timing", ok,
                "同频且 WNS ≥ 0" if ok else "；".join(problems))


def gate_pareto(pair: Dict[str, Any], tolerance: float = 0.02) -> Gate:
    """Non-dominance, not "no column may get worse".

    A structural step that buys 65% of the cycles with 8% more area is a
    *trade*, and trades are the whole point of an efficiency comparison.  What
    must be refused is a step that is worse in every dimension (dominated), or
    one that improves nothing at all — otherwise the table slowly fills up with
    experiments that bought nothing.
    """
    before: Arm = pair["before"]
    after: Arm = pair["after"]
    worse: List[str] = []
    better: List[str] = []
    for key in _PARETO_KEYS:
        b, a = getattr(before, key), getattr(after, key)
        if b is None or a is None:
            continue
        delta = (a - b) / b if b else 0.0
        if delta > tolerance:
            worse.append("%s %+.1f%%" % (key, 100 * delta))
        elif delta < -tolerance:
            better.append("%s %+.1f%%" % (key, 100 * delta))
    if not better:
        return Gate("cv.pareto", False,
                    "没有任何指标改善超过 %.0f%%%s"
                    % (100 * tolerance, ("；变差：%s" % ", ".join(worse)) if worse else ""))
    if worse:
        return Gate("cv.pareto", True,
                    "以 %s 换 %s（非支配点，需在报告里写成权衡）"
                    % (", ".join(worse), ", ".join(better)))
    return Gate("cv.pareto", True, "全面改善：%s" % ", ".join(better))


def run_gates(pair: Dict[str, Any]) -> List[Gate]:
    return [
        gate_identity(pair),
        gate_single_variable(pair),
        gate_functional(pair),
        gate_accuracy(pair),
        gate_timing(pair),
        gate_pareto(pair),
    ]


# ------------------------------------------------------------------ diagnose
def diagnose(arm: Arm) -> Dict[str, Any]:
    """Read the reference's metric vector and name the binding constraint.

    The order is deliberate: an agent that optimises "the number that looks
    improvable" picks the wrong knob about half the time.  What binds is decided
    by *which limit is close*, not by which column is large.
    """
    m_r, m_a = arm.rmse_margin, arm.maxae_margin
    margins = [m for m in (m_r, m_a) if m is not None]
    accuracy_margin = min(margins) if margins else None
    return {
        "accuracy_margin": accuracy_margin,
        "reg_share": arm.reg_share,
        "compute_share": arm.compute_share,
        "wns_ns": arm.wns_ns,
        "area_um2": arm.area_um2,
        "cycles": arm.cycles,
        "binding": _binding(accuracy_margin, arm),
    }


def _binding(accuracy_margin: Optional[float], arm: Arm) -> str:
    if accuracy_margin is None:
        return "unknown"
    if accuracy_margin < 2.0:
        return "accuracy（精度已贴限，任何再省精度的动作都不可行）"
    if arm.reg_share is not None and arm.reg_share > 0.35:
        return "area（寄存器占比 %.0f%%，面积与功耗由存储宽度决定）" % (100 * arm.reg_share)
    if arm.compute_share is not None and arm.compute_share > 0.8:
        return "cycles（纯计算占 %.0f%%，装载不是瓶颈，要靠并行度/调度）" % (100 * arm.compute_share)
    if arm.wns_ns is not None and arm.wns_ns < 0.1:
        return "timing（WNS 已贴 0，任何加逻辑的动作都要先证明时序还站得住）"
    return "throughput"


# ---------------------------------------------------------------- elasticity
def elasticity(pair: Dict[str, Any]) -> Dict[str, Any]:
    """What the declared change actually bought, per unit of the knob."""
    b: Arm = pair["before"]
    a: Arm = pair["after"]
    def rel(x, y):
        return None if not x or y is None else (y - x) / x
    out = {
        "area": rel(b.area_um2, a.area_um2),
        "delay": rel(b.delay_us, a.delay_us),
        "energy": rel(b.energy_nj, a.energy_nj),
        "rmse": rel(b.rmse, a.rmse),
    }
    jb = (b.area_um2, b.delay_us, b.energy_nj)
    ja = (a.area_um2, a.delay_us, a.energy_nj)
    if all(jb) and all(ja):
        out["j"] = _j(b, a)
    knob = pair["changed"]
    vb, va = b.variables.get(knob), a.variables.get(knob)
    try:
        step = abs(float(va) - float(vb))
    except (TypeError, ValueError):
        step = None
    if step:
        out["per_unit"] = {k: (v / step if v is not None else None)
                           for k, v in out.items() if k in ("area", "delay", "energy")}
    return out


def _j(ref: Arm, cand: Arm) -> Optional[float]:
    ratios = []
    for key in _PARETO_KEYS:
        r, c = getattr(ref, key), getattr(cand, key)
        if not r or not c:
            return None
        ratios.append(r / c)
    return math.prod(ratios) ** (1.0 / len(ratios))


# ------------------------------------------------------------------ guidance
def proposals(pair: Dict[str, Any], diag: Dict[str, Any],
              elas: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Ranked next single-variable experiments, each with its precondition.

    Nothing here is invented: the projected number is the *measured* elasticity
    scaled by the knob step, and every entry says whether that projection is
    measured, modeled, or plain unknown.
    """
    after: Arm = pair["after"]
    repo = pair.get("repo_root")
    queue: List[Dict[str, Any]] = []
    for item in pair["next_candidates"]:
        name = str(item.get("name") or item.get("changed") or "?")
        pre = list(item.get("preconditions") or [])
        queue.append({
            "name": name,
            "changed": str(item.get("changed") or name),
            "from": item.get("from"), "to": item.get("to"),
            "evidence": str(item.get("evidence") or "none"),
            "rationale": str(item.get("rationale") or ""),
            "spends": [str(x) for x in (item.get("spends") or [])],
            "preconditions": pre,
            "projected": item.get("projected") or {},
            "ready": all(_precondition_ok(x, repo) for x in pre),
        })
    for p in queue:
        p["score"] = _score(p, diag, elas)
    queue.sort(key=lambda p: (p["ready"], p["score"]), reverse=True)
    return queue


def _precondition_ok(item: Any, repo: Optional[Path]) -> bool:
    """Only preconditions that are mechanically checkable may block a proposal.

    ``vectors`` (the test vector set for a new numeric format) is the one that
    actually bites: without `*_exp_<cfg>.hex` the arm cannot even simulate, so
    running it is not an experiment but a crash.  ``note`` entries are advisory
    and never hide an entry from the queue — a proposal the operator must judge
    is still a proposal.
    """
    if not isinstance(item, dict):
        return True
    kind = str(item.get("kind") or "note")
    if kind == "vectors":
        cfg = str(item.get("cfg") or "")
        if repo is None or not cfg:
            return False
        hits = list((repo / "tb" / "vectors").glob("*/%s_exp_%s.hex" % ("*", cfg)))
        return bool(hits)
    return True


def _score(p: Dict[str, Any], diag: Dict[str, Any], elas: Dict[str, Any]) -> float:
    """Expected J gain per unit of risk, from measured elasticity where we have it."""
    base = 0.0
    ev = p["evidence"]
    proj = p["projected"]
    if ev == "measured" and proj.get("j_gain"):
        base = float(proj["j_gain"])
    elif ev == "modeled" and proj.get("j_gain"):
        base = 0.6 * float(proj["j_gain"])
    elif ev == "none":
        base = 0.35          # informational value: must be run to learn anything
    # a knob that spends accuracy we do not have is worth nothing
    acm = diag.get("accuracy_margin")
    if "accuracy" in p.get("spends", []) and acm is not None and acm < 1.5 * float(
            p.get("margin_guard") or 1.5):
        base = 0.0
    # timing is a hard wall: WNS already at zero means any added logic is a risk
    if "timing" in p.get("spends", []):
        wns = diag.get("wns_ns")
        if wns is not None and wns < 0.05:
            base *= 0.5
    return base


# ---------------------------------------------------------------- rendering
def to_markdown(pair: Dict[str, Any]) -> str:
    b: Arm = pair["before"]
    a: Arm = pair["after"]
    lim = pair["limits"]
    v = pair["changed"]
    lines = ["### 表 3　单变量优化对照", ""]
    lines.append("> 改变的变量：%s（%s → %s）；其余保持一致的条件：%s。"
                 % (v, b.variables.get(v, EMPTY), a.variables.get(v, EMPTY),
                    "、".join("%s=%s" % kv for kv in pair["conditions"].items()) or EMPTY))
    lines.append("")
    rows = [
        ("变量取值", "%s / %s" % (b.variables.get(v, EMPTY), a.variables.get(v, EMPTY))),
        ("最大单帧 RMSE", "%s / %s" % (_f(b.rmse, 6), _f(a.rmse, 6))),
        ("最大绝对误差", "%s / %s" % (_f(b.maxae, 6), _f(a.maxae, 6))),
        ("综合面积（μm²）", "%s / %s" % (_f(b.area_um2, 1), _f(a.area_um2, 1))),
        ("完整任务时延（μs）", "%s / %s" % (_f(b.delay_us, 2), _f(a.delay_us, 2))),
        ("单任务能耗（nJ）", "%s / %s" % (_f(b.energy_nj, 3), _f(a.energy_nj, 3))),
    ]
    lines.append("| 项目 | 调整前 | 调整后 |")
    lines.append("|---|---|---|")
    for label, val in rows:
        left, _, right = val.partition(" / ")
        lines.append("| %s | %s | %s |" % (label, left, right))
    lines.append("")
    lines.append("**结论**：%s" % _conclusion(pair, b, a, lim))
    return "\n".join(lines) + "\n"


def _conclusion(pair: Dict[str, Any], b: Arm, a: Arm, lim: Dict[str, Any]) -> str:
    elas = elasticity(pair)
    parts = []
    if elas.get("area") is not None:
        parts.append("面积 %+.1f%%" % (100 * elas["area"]))
    if elas.get("delay") is not None:
        parts.append("时延 %+.1f%%" % (100 * elas["delay"]))
    if elas.get("energy") is not None:
        parts.append("能耗 %+.1f%%" % (100 * elas["energy"]))
    if elas.get("rmse") is not None:
        parts.append("RMSE %+.1f%%（余量 %.0f× → %.0f×）"
                     % (100 * elas["rmse"], b.rmse_margin or 0, a.rmse_margin or 0))
    if elas.get("j"):
        parts.append("J=%.2f" % elas["j"])
    return "单变量 %s 的代价与收益：%s。" % (pair["changed"], "，".join(parts))


def to_report(pair: Dict[str, Any]) -> Dict[str, Any]:
    gates = run_gates(pair)
    diag = diagnose(pair["before"])
    elas = elasticity(pair)
    queue = proposals(pair, diag, elas)
    return {"name": pair["name"], "gates": gates, "diagnose": diag,
            "elasticity": elas, "queue": queue,
            "verdict": all(g.ok for g in gates)}


def _pre_s(item: Any) -> str:
    if not isinstance(item, dict):
        return str(item)
    kind = str(item.get("kind") or "note")
    if kind == "vectors":
        return "需向量集 %s" % item.get("cfg", "?")
    return str(item.get("text") or kind)


def _f(v: Optional[float], nd: int) -> str:
    return EMPTY if v is None else ("%.*f" % (nd, v))


def render_report(pair: Dict[str, Any]) -> str:
    rep = to_report(pair)
    lines = [to_markdown(pair)]
    lines.append("#### 控制变量门控")
    lines.append("")
    lines.append("| 门控 | 结论 | 依据 |")
    lines.append("|---|---|---|")
    for g in rep["gates"]:
        lines.append("| %s | %s | %s |" % (g.name, "PASS" if g.ok else "BLOCK", g.detail))
    d = rep["diagnose"]
    lines.append("")
    lines.append("#### 现状诊断（{label}）".format(label=pair["before"].label))
    lines.append("")
    lines.append("- 精度余量：RMSE %.0f× / max|e| %.0f×（限值 %.2f / %.2f）"
                 % (d["accuracy_margin"] or 0,
                    pair["before"].maxae_margin or 0,
                    pair["limits"]["rmse"], pair["limits"]["maxae"]))
    lines.append("- 寄存器占比：%s（%s / %s 单元）"
                 % ("%.1f%%" % (100 * d["reg_share"]) if d["reg_share"] else EMPTY,
                    pair["before"].regs, pair["before"].cells))
    lines.append("- 纯计算占比：%s（%s 拍中 %s 拍是装载后的计算）"
                 % ("%.1f%%" % (100 * d["compute_share"]) if d["compute_share"] else EMPTY,
                    pair["before"].cycles,
                    (pair["before"].cycles or 0) - (pair["before"].ld or 0)))
    lines.append("- **当前卡点：%s**" % d["binding"])
    if rep["queue"]:
        lines.append("")
        lines.append("#### 下一步实验队列")
        lines.append("")
        lines.append("| 变量 | 建议取值 | 证据 | 投影 | 前置条件 | 评分 |")
        lines.append("|---|---|---|---|---|---|")
        for p in rep["queue"]:
            proj = p["projected"]
            proj_s = ", ".join("%s=%s" % kv for kv in proj.items()) or EMPTY
            lines.append("| %s | %s → %s | %s | %s | %s | %.2f |" % (
                p["changed"], p["from"], p["to"], p["evidence"], proj_s,
                "；".join(_pre_s(x) for x in p["preconditions"]) or EMPTY, p["score"]))
    lines.append("")
    lines.append("**判定**：%s" % ("这一对成立，可以进表 3。" if rep["verdict"]
                                else "这一对不成立，先修门控再报数。"))
    return "\n".join(lines) + "\n"


__all__ = [
    "Arm", "ControlledError", "Gate", "DEFAULT_LIMITS",
    "diagnose", "elasticity", "gate_accuracy", "gate_functional", "gate_identity",
    "gate_pareto", "gate_single_variable", "gate_timing", "load_arm", "load_pair",
    "proposals", "render_report", "run_gates", "to_markdown", "to_report",
]
