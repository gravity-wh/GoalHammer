"""Run a repository's *own* flow on the EDA host, and shape the result as a release.

`gh simflow` and `gh synth` both drive tools directly: they own the filelist,
the defines, the argv.  That is right when the repo has no flow of its own, and
wrong when it does.  A repo that ships `Makefile` + `flow/synth/run_syn.sh` +
`config/pdk.mk` has already encoded decisions we would only re-derive badly:

* which corner tag matches which `.lib` (SMIC40 tt is `TT_25C_1V10`, not 0.9 V);
* that SMIC40's `.lib` carries real cell area, so `read_physical -lef` must be
  skipped (`PHYS-10` otherwise) while GPDK045 is the opposite;
* that the three quantisation macros must reach Genus as `+define+` inside the
  filelist because `read_hdl -define` and `-f` cannot coexist (`HDL-12`);
* that `.svh` files stay *in* the filelist, because `attn_math.svh` holds
  `function automatic` bodies that must be compiled once at `$unit` scope -
  dropping them turns into dozens of "Unresolved subprogram reference".

Re-implementing any of that here would fork the truth.  So this module does the
three things the repo's flow cannot do for itself:

1. **Verify the sources are the ones we think.**  A push that half-succeeded
   looks exactly like a synthesis bug: Genus reports an unresolved function
   that exists locally.  Every file is shipped by tar *and* checked by sha1
   afterwards, so "stale remote tree" is ruled out before a single tool runs.
2. **Judge the run by its own words.**  The flow prints `[syn] DONE` on success
   and `[syn] FATAL:` on failure, and `make` returns 0 either way when the
   failure is caught inside Tcl.  Exit code alone cannot decide; the markers
   can.  `expect` / `reject` in the plan make that explicit data.
3. **Translate `metrics.csv` into the release shape.**  The repo writes
   `key,value` lines (`area_um2`, `wns_ns`, `power_mw`, ...).  Hammer's
   evaluator reads `synthesis.outputs.*`.  Neither side is wrong; they just
   speak different dialects, and the translation is recorded field by field in
   `goalhammer.repoflow.sources` so a number can always be traced to its report.
"""

from __future__ import annotations

import hashlib
import io
import json
import posixpath
import shlex
import tarfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from goalhammer.platform.ssh import SSHHost, push_bytes, run_script


class RepoFlowError(Exception):
    """The plan is inconsistent, or the remote tree does not match it."""


#: Files the flow writes that are worth keeping even when the run fails.
DEFAULT_KEEP = ("metrics.csv", "syn.log", "area.rpt", "timing.rpt", "timing_10.rpt",
                "power.rpt", "qor.rpt", "netlist.v", "netlist.sdc", "constraints.sdc",
                "filelist.clean.f")

#: `metrics.csv` keys that mean the same thing in Hammer's IR, with units fixed
#: by the repo (um2 / ns / mW).  Anything else is carried through untouched.
METRIC_TO_OUTPUT = {
    "area_um2": "area",
    "cells": "cells",
    "regs": "registers",
    "wns_ns": "wns_ns",
    "tns_ns": "tns_ns",
    "power_mw": "power_mw",
    "fmax_mhz": "fmax_mhz",
}


@dataclass
class RepoPlan:
    name: str
    local_root: Path
    remote_root: str
    target: str
    activity: str = "synthesis"
    workdir: str = "."
    make_vars: Dict[str, str] = field(default_factory=dict)
    run_dir: str = ""
    sync: List[str] = field(default_factory=list)
    keep: List[str] = field(default_factory=lambda: list(DEFAULT_KEEP))
    #: Extra files to pull, given relative to the remote workdir.  The repo's
    #: `manifest` target writes `runs/<TAG>/INFO.txt` *above* the run dir, so a
    #: keep-list relative to run_dir can never reach it.
    also: List[str] = field(default_factory=list)
    expect: List[str] = field(default_factory=lambda: ["DONE"])
    reject: List[str] = field(default_factory=list)
    timeout_s: int = 7200
    env: Dict[str, str] = field(default_factory=dict)

    @property
    def remote_work(self) -> str:
        return posixpath.normpath(posixpath.join(self.remote_root, self.workdir))

    @property
    def remote_run(self) -> str:
        if not self.run_dir:
            raise RepoFlowError("plan has no run_dir: cannot tell where the flow writes")
        return posixpath.normpath(posixpath.join(self.remote_work, self.run_dir))


def load_plan(path: str | Path) -> RepoPlan:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    missing = [k for k in ("name", "local_root", "remote_root", "target", "run_dir")
               if not raw.get(k)]
    if missing:
        raise RepoFlowError("plan is missing required field(s): %s" % ", ".join(missing))
    make = raw.get("make") or {}
    plan = RepoPlan(
        name=raw["name"],
        local_root=Path(raw["local_root"]).expanduser(),
        remote_root=raw["remote_root"],
        target=raw.get("target") or make.get("target") or "",
        activity=raw.get("activity") or "synthesis",
        workdir=raw.get("workdir") or ".",
        make_vars={str(k): str(v) for k, v in (raw.get("vars") or make.get("vars") or {}).items()},
        run_dir=raw["run_dir"],
        sync=list(raw.get("sync") or []),
        keep=list(raw.get("keep") or DEFAULT_KEEP),
        also=list(raw.get("also") or []),
        expect=list(raw.get("expect") or ["DONE"]),
        reject=list(raw.get("reject") or []),
        timeout_s=int(raw.get("timeout") or 7200),
        env={str(k): str(v) for k, v in (raw.get("env") or {}).items()},
    )
    if not plan.local_root.is_dir():
        raise RepoFlowError("local_root is not a directory: %s" % plan.local_root)
    if not plan.target:
        raise RepoFlowError("plan has no make target")
    if not plan.sync:
        raise RepoFlowError("plan has no sync list: refusing to run against an unverified tree")
    for rel in plan.sync:
        if not (plan.local_root / rel).exists():
            raise RepoFlowError("sync entry not found locally: %s" % rel)
    return plan


# --------------------------------------------------------------------------- sync
def _tar_sync(plan: RepoPlan) -> bytes:
    """Pack exactly the paths in `sync`, preserving repo-relative names.

    Directories are walked; the archive holds `flow/synth/syn.tcl`-style names,
    so extraction into the remote workdir restores the tree without guessing.
    Symlinks are skipped: a link that resolves differently remotely is a silent
    source of "the file is there but it is not this file".
    """
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for rel in plan.sync:
            base = plan.local_root / rel
            if base.is_file():
                tar.add(base, arcname=rel)
                continue
            for p in sorted(base.rglob("*")):
                if p.is_file() and not p.is_symlink():
                    tar.add(p, arcname=str(p.relative_to(plan.local_root)).replace("\\", "/"))
    return buf.getvalue()


def _local_hashes(plan: RepoPlan) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for rel in plan.sync:
        base = plan.local_root / rel
        files = [base] if base.is_file() else [
            p for p in sorted(base.rglob("*")) if p.is_file() and not p.is_symlink()]
        for p in files:
            name = str(p.relative_to(plan.local_root)).replace("\\", "/")
            out[name] = hashlib.sha1(p.read_bytes()).hexdigest()
    return out


def sync_tree(plan: RepoPlan, host: SSHHost) -> Dict[str, Any]:
    """Ship the tree, then prove the remote copy is byte-identical."""
    local = _local_hashes(plan)
    tarball = _tar_sync(plan)
    remote_tar = "/tmp/gh_repoflow_%s.tgz" % hashlib.sha1(plan.name.encode()).hexdigest()[:12]
    push_bytes(tarball, remote_tar, host=host)
    run_script("mkdir -p %s && tar xzf %s -C %s" % (
        shlex.quote(plan.remote_work), shlex.quote(remote_tar),
        shlex.quote(plan.remote_work)), host=host, timeout_s=300)

    names = sorted(local)
    listing = run_script(
        "cd %s && sha1sum %s" % (shlex.quote(plan.remote_work),
                                 " ".join(shlex.quote(n) for n in names)),
        host=host, timeout_s=300, max_output=4 * 1024 * 1024)
    remote: Dict[str, str] = {}
    for line in listing.output.splitlines():
        parts = line.split(None, 1)
        if len(parts) == 2 and len(parts[0]) == 40:
            remote[parts[1].strip()] = parts[0]
    diff = [n for n in names if remote.get(n) != local[n]]
    return {"files": len(names), "bytes": len(tarball), "mismatch": diff,
            "identical": not diff}


# --------------------------------------------------------------------------- run
def _run_script(plan: RepoPlan, log: str) -> str:
    q = shlex.quote
    exports = " ".join("%s=%s" % (k, q(v)) for k, v in plan.env.items())
    args = " ".join("%s=%s" % (k, q(v)) for k, v in plan.make_vars.items())
    return f"""set +e
cd {q(plan.remote_work)} || exit 97
{exports}
# The repo's own flow refuses to start while another genus owns the license.
if command -v genus >/dev/null 2>&1; then
  if pgrep -x genus >/dev/null 2>&1; then
    echo "[gh] REFUSED: a genus process is already running (licence + CPU)"
    pgrep -a -x genus | head -5
    exit 96
  fi
fi
make {plan.target} {args} > {q(log)} 2>&1
echo MAKE_RC=$?
"""


def run_flow(plan: RepoPlan, *, release_dir: Optional[str] = None,
             host: Optional[SSHHost] = None, timeout_s: Optional[int] = None) -> Dict[str, Any]:
    host = host or SSHHost()
    budget = timeout_s or plan.timeout_s
    log = posixpath.join(plan.remote_work, "%s.make.log" % plan.name)

    sync = sync_tree(plan, host)
    if not sync["identical"]:
        return {"plan": plan.name, "stage": "sync", "passed": False,
                "remote_dir": plan.remote_work, "sync": sync,
                "log_tail": "source mismatch after push: %s" % ", ".join(sync["mismatch"][:8])}

    obs = run_script(_run_script(plan, log), host=host, timeout_s=budget + 300,
                     max_output=4000)
    tail = run_script("tail -c 6000 %s" % shlex.quote(log), host=host, timeout_s=120,
                      max_output=8000).output
    make_rc = None
    for line in obs.output.splitlines():
        if line.startswith("MAKE_RC="):
            try:
                make_rc = int(line.split("=", 1)[1])
            except ValueError:
                pass

    # Markers decide, not the exit code: the flow catches Tcl errors and exits
    # 1, but `make` also returns 0 when a recipe swallows the failure.
    missing_expect = [m for m in plan.expect if m not in tail]
    hit_reject = [m for m in plan.reject if m in tail]
    ran = make_rc == 0 and not missing_expect and not hit_reject

    metrics = _collect(plan, host, release_dir)
    passed = ran and metrics["values"].get("area_um2") not in (None, 0.0, "0")

    doc = {
        "vlsi.builtins": {"is_complete": bool(passed)},
        plan.activity: {
            "inputs": {"top": metrics["values"].get("top", ""),
                       "clock_ns": metrics["values"].get("clk_ns", "")},
            "outputs": _outputs(metrics),
        },
        "goalhammer.repoflow": {
            "plan": plan.name, "target": plan.target, "vars": plan.make_vars,
            "remote_dir": plan.remote_run, "make_rc": make_rc,
            **{k: v for k, v in metrics.items() if k != "values"},
            "sync": {"files": sync["files"], "identical": sync["identical"]},
            "expect_missing": missing_expect, "reject_hit": hit_reject,
            "passed": bool(passed), "log": log,
        },
    }
    out_dir = Path(release_dir).resolve() if release_dir else Path("obj") / plan.name
    out_dir.mkdir(parents=True, exist_ok=True)
    rel = out_dir / ("%s-output.json" % plan.activity)
    rel.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"plan": plan.name, "stage": "done", "make_rc": make_rc,
            "metrics": metrics["values"], "passed": bool(passed),
            "release": str(rel), "remote_dir": plan.remote_run,
            "artifacts": metrics["artifacts"], "log_tail": tail[-2000:]}


def _outputs(metrics: Dict[str, Any]) -> Dict[str, Any]:
    values = metrics["values"]
    outs: Dict[str, Any] = {}
    for key, name in METRIC_TO_OUTPUT.items():
        v = values.get(key)
        if v not in (None, "", "MISSING"):
            outs[name] = v
    netlist = values.get("_netlist")
    sdc = values.get("_sdc")
    if netlist:
        outs["output_files"] = [netlist]
    if sdc:
        outs["output_sdc"] = sdc
    return outs


def _collect(plan: RepoPlan, host: SSHHost, release_dir: Optional[str]) -> Dict[str, Any]:
    """Pull the run directory and read `metrics.csv` the way the repo wrote it."""
    import subprocess

    out_dir = Path(release_dir).resolve() if release_dir else Path("obj") / plan.name
    out_dir.mkdir(parents=True, exist_ok=True)
    artifacts: List[str] = []
    targets = [posixpath.join(plan.remote_run, n) for n in plan.keep]
    targets += [posixpath.join(plan.remote_work, n) for n in plan.also]
    for remote in targets:
        # Keep the repo-relative tail, so two `also` entries with the same
        # basename cannot silently overwrite each other in the local obj_dir.
        leaf = posixpath.basename(remote)
        dest = out_dir / leaf
        proc = subprocess.run(
            ["scp", "-q", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
             "-o", "ConnectTimeout=15", "%s:%s" % (host.alias, remote), str(dest)],
            capture_output=True, text=True)
        if proc.returncode == 0:
            artifacts.append(str(dest))

    values: Dict[str, Any] = {}
    csv = out_dir / "metrics.csv"
    if csv.is_file():
        for line in csv.read_text(encoding="utf-8", errors="replace").splitlines():
            if "," not in line:
                continue
            k, v = line.split(",", 1)
            values[k.strip()] = _num(v.strip())
    for name, key in (("netlist.v", "_netlist"), ("netlist.sdc", "_sdc")):
        if (out_dir / name).is_file():
            values[key] = posixpath.join(plan.remote_run, name)
    return {"values": values, "artifacts": artifacts,
            "sources": {k: "metrics.csv" for k in values if not k.startswith("_")}}


def _num(v: str) -> Any:
    if v.upper() == "MISSING" or v == "":
        return None
    try:
        f = float(v)
    except ValueError:
        return v
    return int(f) if f.is_integer() and abs(f) < 1e15 and "." not in v else f


__all__ = ["RepoFlowError", "RepoPlan", "load_plan", "sync_tree", "run_flow"]
