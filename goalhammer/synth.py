"""Run a real `hammer-vlsi` activity on the EDA host, from a plan.

`gh plan` builds the argv a goal implies; this module is the part that finally
*executes* it — the missing link while only VCS/Verdi were licensed.  It exists
because three things must be true before Hammer can run on vm102 and none of
them belongs in the invocation builder:

1. **The technology config is generated, not hand-written.**  Hammer YAML has
   no `$VAR` expansion, so `technology.sky130.sky130A: "$SKY130A"` silently
   becomes a literal string and the tech hook fails at library-read time with a
   message about `/path/to/...`.  Paths are therefore resolved in Python and
   emitted as absolutes.
2. **The SRAM keys must be absent.**  `technology.sky130.sram22_sky130_macros`
   + `vlsi.inputs.sram_parameters` make Hammer pre-compile every macro in the
   sram22 cache, and that cache has no entry for `tt_025C_1v80`; the run dies
   with `SRAM cache does not support corner ...` before any synthesis starts.
   A design that instantiates no SRAM macro must not ask for one.
3. **The plugin's release is not the whole story.**  `hammer.synthesis.yosys`
   writes `syn-output.json` with only SDC + register lists; area and cell count
   live in `<top>.synth_stat.txt` and the netlist is `<top>.mapped.v`.  The
   evaluator's `synthesis.ppa` gate requires `synthesis.outputs.output_files`,
   so an unfilled release reads as *"synthesis produced no netlist"* — a false
   failure.  This module completes the release from the plugin's own artifacts
   and records where every number came from.
"""

from __future__ import annotations

import json
import re
import shlex
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from goalhammer.platform.ssh import SSHHost, push_bytes, run_script

DEFAULT_ENV = "source /opt/PDKs/sky130-openroad/activate.sh"
DEFAULT_SKY130A = "/opt/PDKs/sky130-openroad/conda-sky130/share/pdk/sky130A"

AREA_RE = re.compile(r"Chip area for module '\\?\w+':\s*([0-9.]+)")
CELLS_RE = re.compile(r"Number of cells:\s*(\d+)")
AREA_UNKNOWN_RE = re.compile(r"Area for cell type (\S+) is unknown")


class SynthError(Exception):
    """The plan is inconsistent, or the host lacks what the plan needs."""


@dataclass
class Plan:
    name: str
    local_root: Path
    remote_root: str
    top: str
    files: List[str]
    activity: str = "synthesis"
    push: List[str] = field(default_factory=list)
    clock_port: str = "clk"
    clock_period: str = "10ns"
    clock_uncertainty: str = "0.1ns"
    corner_name: str = "tt_025C_1v80"
    corner_type: str = "setup"
    corner_voltage: str = "1.8V"
    corner_temp: str = "25C"
    stackup: str = "sky130_fd_sc_hd"
    sky130a: str = DEFAULT_SKY130A
    env_script: str = DEFAULT_ENV
    yosys_bin: str = "/opt/PDKs/sky130-openroad/conda-yosys/bin/yosys"
    openroad_bin: str = "/opt/PDKs/sky130-openroad/conda-openroad/bin/openroad"
    include_dirs: List[str] = field(default_factory=list)
    defines: List[str] = field(default_factory=list)
    extra_design: Dict[str, Any] = field(default_factory=dict)

    @property
    def remote_dir(self) -> str:
        return "%s/%s" % (self.remote_root.rstrip("/"), self.name)

    @property
    def rundir(self) -> str:
        return self.remote_dir + "/runs/" + self.activity[:3]

    @property
    def objdir(self) -> str:
        return self.remote_dir + "/obj"


def load_plan(path: str | Path) -> Plan:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    missing = [k for k in ("name", "local_root", "remote_root", "top", "files")
               if not raw.get(k)]
    if missing:
        raise SynthError("plan is missing required field(s): %s" % ", ".join(missing))
    clock = raw.get("clock") or {}
    corner = raw.get("corner") or {}
    plan = Plan(
        name=raw["name"],
        local_root=Path(raw["local_root"]).expanduser(),
        remote_root=raw["remote_root"],
        top=raw["top"],
        files=list(raw["files"]),
        activity=raw.get("activity") or "synthesis",
        push=list(raw.get("push") or raw["files"]),
        clock_port=clock.get("port") or "clk",
        clock_period=str(clock.get("period") or "10ns"),
        clock_uncertainty=str(clock.get("uncertainty") or "0.1ns"),
        corner_name=corner.get("name") or "tt_025C_1v80",
        corner_type=corner.get("type") or "setup",
        corner_voltage=str(corner.get("voltage") or "1.8V"),
        corner_temp=str(corner.get("temp") or "25C"),
        stackup=raw.get("stackup") or "sky130_fd_sc_hd",
        sky130a=raw.get("sky130a") or DEFAULT_SKY130A,
        env_script=raw.get("env") or DEFAULT_ENV,
        yosys_bin=raw.get("yosys_bin") or Plan.yosys_bin,
        openroad_bin=raw.get("openroad_bin") or Plan.openroad_bin,
        include_dirs=list(raw.get("include_dirs") or []),
        defines=list(raw.get("defines") or []),
        extra_design=dict(raw.get("extra_design") or {}),
    )
    for f in plan.files:
        if not (plan.local_root / f).is_file():
            raise SynthError("input file not found locally: %s" % (plan.local_root / f))
    return plan


def _tech_yaml(plan: Plan) -> str:
    return f"""# Generated by goalhammer — absolute paths only (Hammer YAML has no $VAR).
# SRAM keys are intentionally absent: the sram22 cache has no {plan.corner_name}
# entry, and requesting one aborts the run before synthesis starts.
vlsi.core.technology: "hammer.technology.sky130"
vlsi.core.node: 130
vlsi.core.build_system: "make"
technology.sky130.sky130A: "{plan.sky130a}"
technology.core.stackup: "{plan.stackup}"
vlsi.core.synthesis_tool: "hammer.synthesis.yosys"
vlsi.core.par_tool: "hammer.par.openroad"
synthesis.yosys.yosys_bin: "{plan.yosys_bin}"
par.openroad.openroad_bin: "{plan.openroad_bin}"
par.openroad.create_archive_mode: "none"
par.openroad.write_reports: false
"""


def _design_yaml(plan: Plan) -> str:
    remote_files = ["%s/src/%s" % (plan.remote_dir, f) for f in plan.files]
    lines = [
        'vlsi.inputs.design_name: "%s"' % plan.name,
        'synthesis.inputs.top_module: "%s"' % plan.top,
        "synthesis.inputs.input_files:",
        *['  - "%s"' % f for f in remote_files],
        "vlsi.inputs.clocks:",
        '  - name: "%s"' % plan.clock_port,
        '    period: "%s"' % plan.clock_period,
        '    port: "%s"' % plan.clock_port,
        '    uncertainty: "%s"' % plan.clock_uncertainty,
        "vlsi.inputs.mmmc_corners:",
        '  - name: "%s"' % plan.corner_name,
        '    type: "%s"' % plan.corner_type,
        '    voltage: "%s"' % plan.corner_voltage,
        '    temp: "%s"' % plan.corner_temp,
        "vlsi.inputs.placement_constraints: []",
    ]
    for k, v in plan.extra_design.items():
        lines.append("%s: %s" % (k, json.dumps(v)))
    return "\n".join(lines) + "\n"


def _run_script(plan: Plan) -> str:
    q = shlex.quote
    return f"""set +e
set -o pipefail
{plan.env_script} > /dev/null 2>&1
cd {q(plan.remote_dir)} || exit 97
mkdir -p {q(plan.objdir)} {q(plan.rundir)}
hammer-vlsi {plan.activity} -p tech.yml -p design.yml \\
    --obj_dir {q(plan.objdir)} --{plan.activity[:3]}_rundir {q(plan.rundir)} \\
    -o gh-{plan.activity}-output.json > hammer.log 2>&1
echo HAMMER_RC=$?
echo "--- key errors ---"
grep -nE "ERROR|Error-|error:|assert|Traceback" hammer.log | head -8
"""


def _pull(paths: Sequence[str], dest: Path, host: SSHHost) -> List[str]:
    import subprocess
    dest.mkdir(parents=True, exist_ok=True)
    got: List[str] = []
    for remote in paths:
        proc = subprocess.run(
            ["scp", "-q", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
             "-o", "ConnectTimeout=15", "%s:%s" % (host.alias, remote), str(dest)],
            capture_output=True, text=True)
        if proc.returncode == 0:
            got.append(str(dest / Path(remote).name))
    return got


def parse_synth_stat(text: str) -> Dict[str, Any]:
    """Pull area and cell count out of yosys' `stat` report."""
    m_area = AREA_RE.search(text)
    m_cells = CELLS_RE.search(text)
    unknown = sorted(set(AREA_UNKNOWN_RE.findall(text)))
    return {
        "area_um2": float(m_area.group(1)) if m_area else None,
        "cells": int(m_cells.group(1)) if m_cells else None,
        "area_unknown_cells": unknown,
    }


def run_synth(plan: Plan, *, release_dir: Optional[str] = None,
              host: Optional[SSHHost] = None, timeout_s: int = 1800) -> Dict[str, Any]:
    host = host or SSHHost()
    # 1. ship sources (under <remote>/src, keeping the repo-relative path)
    dirs = sorted({"%s/src/%s" % (plan.remote_dir, str(Path(f).parent))
                   for f in plan.push})
    run_script("mkdir -p %s %s && mkdir -p %s %s" % (
        shlex.quote(plan.remote_dir),
        " ".join(shlex.quote(d) for d in dirs),
        shlex.quote(plan.objdir), shlex.quote(plan.rundir)),
        host=host, timeout_s=120)
    for f in plan.push:
        push_bytes((plan.local_root / f).read_bytes(),
                   "%s/src/%s" % (plan.remote_dir, f), host=host)
    push_bytes(_tech_yaml(plan).encode(), plan.remote_dir + "/tech.yml", host=host)
    push_bytes(_design_yaml(plan).encode(), plan.remote_dir + "/design.yml", host=host)

    # 2. run the activity
    obs = run_script(_run_script(plan), host=host, timeout_s=timeout_s, max_output=8000)
    rc = 0 if "HAMMER_RC=0" in obs.output else -1

    # 3. collect artifacts
    stat_name = "%s/%s.synth_stat.txt" % (plan.rundir, plan.top)
    netlist = "%s/%s.mapped.v" % (plan.rundir, plan.top)
    release = "%s/gh-%s-output.json" % (plan.remote_dir, plan.activity)
    out_dir = Path(release_dir).resolve() if release_dir else Path("obj") / plan.name
    out_dir.mkdir(parents=True, exist_ok=True)
    pulled = _pull([release, stat_name, netlist,
                    "%s/hammer.log" % plan.remote_dir], out_dir, host)
    stat_text = ""
    stat_path = out_dir / Path(stat_name).name
    if stat_path.is_file():
        stat_text = stat_path.read_text(encoding="utf-8", errors="replace")
    metrics = parse_synth_stat(stat_text)

    rel_local = out_dir / Path(release).name
    data: Dict[str, Any] = {}
    if rel_local.is_file():
        data = json.loads(rel_local.read_text(encoding="utf-8"))
    # Hammer writes *flat dotted* keys (`synthesis.outputs.sdc`), not nested
    # dicts.  Normalise both shapes; assuming nested silently emptied the
    # release and made the PPA gate report "no SDC" on a run that had one.
    outputs: Dict[str, Any] = {
        k[len("synthesis.outputs."):]: v for k, v in data.items()
        if k.startswith("synthesis.outputs.")
    }
    outputs.update(data.get("synthesis", {}).get("outputs", {}) or {})
    inputs: Dict[str, Any] = {
        k[len("synthesis.inputs."):]: v for k, v in data.items()
        if k.startswith("synthesis.inputs.")
    }
    # Complete the release from the plugin's own artifacts (see module docstring).
    # The yosys plugin fills `synthesis.outputs.sdc`; Hammer's own evaluator and
    # hammer.par.* read `synthesis.outputs.output_sdc`.  Same file, two names.
    outputs.setdefault("output_files", [netlist])
    if not outputs.get("output_sdc") and outputs.get("sdc"):
        outputs["output_sdc"] = outputs["sdc"]
    if metrics["area_um2"] is not None:
        outputs["area"] = metrics["area_um2"]
    if metrics["cells"] is not None:
        outputs["cells"] = metrics["cells"]

    passed = rc == 0 and metrics["area_um2"] not in (None, 0.0)
    release_doc = {
        "vlsi.builtins": {"is_complete": bool(passed)},
        "synthesis": {"inputs": inputs, "outputs": outputs},
        "goalhammer.synth": {
            "plan": plan.name, "activity": plan.activity, "top": plan.top,
            "remote_dir": plan.remote_dir, "hammer_rc": rc,
            "corner": plan.corner_name, "clock": "%s / %s" % (
                plan.clock_period, plan.clock_port),
            "metrics": metrics, "passed": bool(passed),
            "sources": {"area": stat_name if metrics["area_um2"] else "",
                        "cells": stat_name if metrics["cells"] else ""},
            "artifacts": pulled,
        },
    }
    rel_out = out_dir / ("%s-output.json" % plan.activity)
    rel_out.write_text(json.dumps(release_doc, indent=2, ensure_ascii=False),
                       encoding="utf-8")
    return {
        "plan": plan.name, "activity": plan.activity, "rc": rc,
        "metrics": metrics, "passed": bool(passed),
        "release": str(rel_out), "artifacts": pulled,
        "remote_dir": plan.remote_dir, "log_tail": obs.output[-1500:],
    }


__all__ = ["Plan", "SynthError", "load_plan", "parse_synth_stat", "run_synth"]
