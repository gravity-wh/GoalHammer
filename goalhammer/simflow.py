"""Run a repo-shaped simulation flow on the EDA host, from a declarative plan.

`gh sim` covers the smoke-test shape: a handful of flat SV files, one run, a
`TEST_PASS` marker.  A real design repo does not look like that:

* paths are relative to a design root (`rtl/ref/filelist.f`, `tb/sys/tb.sv`),
* the file list carries `+incdir+` lines,
* the testbench needs compile-time defines *and* run-time plusargs
  (vector directory, numeric-format tag, stimulus category, task count),
* one compile is shared by many runs — recompiling per stimulus category is
  the difference between 2 minutes and 20,
* the verdict is a testbench-printed line (`[SUMMARY] ... status=PASS`), not
  an exit code: VCS returns 0 after `$finish` even when the testbench failed.

So this module takes a JSON plan, syncs the design tree, compiles once, runs
N stimulus sets, optionally dumps an FSDB through UCLI (no testbench edit —
the waveform is a runtime decision), proves the wave opens in Verdi, and
writes a Hammer-shaped release plus a human-readable summary.

The plan is data, not code: a new design is a new plan file, and a baseline is
reproducible by re-running the same file.
"""

from __future__ import annotations

import csv
import io
import json
import re
import shlex
import tarfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from goalhammer.platform.ssh import SSHHost, Observation, push_bytes, run_script
from goalhammer.tool.synopsys import SynopsysToolchain

SUMMARY_RE = re.compile(r"^\[SUMMARY\]\s*(.*)$")
KV_RE = re.compile(r"(\w+)=([^\s]+)")

#: Artifacts the run directory always carries; pulled back for the release.
_PULL = ("build.log", "fsdb.do", "sim_wave.log")


class PlanError(Exception):
    """The plan file is missing a field or contradicts itself."""


@dataclass
class RunSpec:
    name: str
    plusargs: List[str] = field(default_factory=list)


@dataclass
class Plan:
    name: str
    local_root: Path
    remote_root: str
    top: str
    filelist: str
    sources: List[str] = field(default_factory=list)
    defines: List[str] = field(default_factory=list)
    pvalues: List[str] = field(default_factory=list)
    include_dirs: List[str] = field(default_factory=list)
    push: List[str] = field(default_factory=list)
    runs: List[RunSpec] = field(default_factory=list)
    wave: Optional[RunSpec] = None
    fsdb_hier: str = ""
    expect: str = "status=PASS"
    reject: str = "status=FAIL"
    timescale: str = "1ns/1ps"
    clock_hint: str = ""

    @property
    def remote_dir(self) -> str:
        return "%s/runs/%s" % (self.remote_root.rstrip("/"), self.name)


def load_plan(path: str | Path) -> Plan:
    p = Path(path)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise PlanError("%s: %s" % (p, exc)) from exc
    required = ("name", "local_root", "remote_root", "top", "filelist")
    missing = [k for k in required if not raw.get(k)]
    if missing:
        raise PlanError("plan is missing required field(s): %s" % ", ".join(missing))
    runs = [RunSpec(str(r.get("name") or "run%d" % i), list(r.get("plusargs") or []))
            for i, r in enumerate(raw.get("runs") or [])]
    wave = raw.get("wave")
    plan = Plan(
        name=raw["name"],
        local_root=Path(raw["local_root"]).expanduser(),
        remote_root=raw["remote_root"],
        top=raw["top"],
        filelist=raw["filelist"],
        sources=list(raw.get("sources") or []),
        defines=list(raw.get("defines") or []),
        pvalues=list(raw.get("pvalues") or []),
        include_dirs=list(raw.get("include_dirs") or []),
        push=list(raw.get("push") or []),
        runs=runs,
        wave=RunSpec(str(wave.get("name") or "wave"), list(wave.get("plusargs") or [])) if wave else None,
        fsdb_hier=raw.get("fsdb_hier") or "",
        expect=raw.get("expect") or "status=PASS",
        reject=raw.get("reject") or "status=FAIL",
        timescale=raw.get("timescale") or "1ns/1ps",
        clock_hint=raw.get("clock_hint") or "",
    )
    if not plan.runs and plan.wave is None:
        raise PlanError("plan has neither `runs` nor `wave` — nothing to execute")
    if plan.wave is not None and not plan.fsdb_hier:
        raise PlanError("`wave` requires `fsdb_hier` (the scope to dump)")
    if not (plan.local_root / plan.filelist).is_file():
        raise PlanError("filelist not found locally: %s" % (plan.local_root / plan.filelist))
    return plan


def parse_summary(text: str) -> Dict[str, str]:
    """Extract the last `[SUMMARY] k=v ...` line as a dict (numbers as str)."""
    found: Dict[str, str] = {}
    for line in text.splitlines():
        m = SUMMARY_RE.match(line.strip())
        if m:
            found = {k: v for k, v in KV_RE.findall(m.group(1))}
    return found


def _tar_tree(root: Path, members: Sequence[str]) -> bytes:
    """tar.gz of selected members, arcnames relative to `root`."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for m in members:
            p = root / m
            if p.is_dir():
                for f in sorted(p.rglob("*")):
                    if f.is_file() and "__pycache__" not in f.parts:
                        tf.add(f, arcname=str(f.relative_to(root)))
            elif p.is_file():
                tf.add(p, arcname=str(p.relative_to(root)))
            else:
                raise PlanError("push member not found: %s" % p)
    return buf.getvalue()


def _pull(paths: Sequence[str], dest: Path, host: SSHHost) -> List[str]:
    """scp a few small files back; missing ones are skipped, not fatal."""
    import subprocess

    dest.mkdir(parents=True, exist_ok=True)
    got: List[str] = []
    for remote in paths:
        proc = subprocess.run(
            ["scp", "-q", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
             "-o", "ConnectTimeout=15", "%s:%s" % (host.alias, remote), str(dest)],
            capture_output=True, text=True,
        )
        if proc.returncode == 0:
            got.append(str(dest / Path(remote).name))
    return got


def _compile(plan: Plan, tc: SynopsysToolchain, *, wave: bool,
             timeout_s: int) -> Observation:
    q = shlex.quote
    rd = plan.remote_dir
    defs = " ".join(q("+define+" + d) for d in plan.defines)
    pvals = " ".join(q("-pvalue+" + v) for v in plan.pvalues)
    incs = " ".join(q("+incdir+" + d) for d in plan.include_dirs)
    srcs = " ".join(q(s) for s in plan.sources)
    pli = ""
    if wave:
        tab = "%s/share/PLI/VCS/linux64/verdi.tab" % tc.verdi_home
        pli = "-P %s +libext+.v+.sv" % q(tab)
    script = f"""set +e
set -o pipefail
cd {q(plan.remote_root)} || exit 97
mkdir -p {q(rd)} || exit 97
export VERDI_HOME={q(tc.verdi_home)}
export PATH={q(tc.vcs_home + '/bin')}:{q(tc.verdi_home + '/bin')}:$PATH
export LD_LIBRARY_PATH={q(tc.verdi_home + '/share/PLI/VCS/linux64')}:$LD_LIBRARY_PATH
{q(tc.vcs_bin)} -full64 -sverilog -timescale={q(plan.timescale)} \\
    -debug_access+all -kdb -line {pli} {pvals} {defs} {incs} \\
    -f {q(plan.filelist)} {srcs} \\
    -Mdir={q(rd + '/csrc')} -o {q(rd + '/simv')} -l {q(rd + '/build.log')}
echo COMPILE_RC=${{PIPESTATUS[0]}}
[ -x {q(rd + '/simv')} ] && echo SIMV_OK || echo SIMV_MISS
grep -iE "^Error|Error-|error:" {q(rd + '/build.log')} | head -10
tail -5 {q(rd + '/build.log')}
"""
    return run_script(script, host=tc.host, timeout_s=timeout_s, max_output=8000)


def _simulate(plan: Plan, tc: SynopsysToolchain, run: RunSpec, *,
              log_name: str, ucli_do: str = "", timeout_s: int) -> Observation:
    q = shlex.quote
    rd = plan.remote_dir
    pargs = " ".join(q(p) for p in run.plusargs)
    ucli = "-ucli -do %s" % q(rd + "/" + ucli_do) if ucli_do else ""
    script = f"""set +e
cd {q(plan.remote_root)} || exit 97
export VERDI_HOME={q(tc.verdi_home)}
export PATH={q(tc.vcs_home + '/bin')}:{q(tc.verdi_home + '/bin')}:$PATH
export LD_LIBRARY_PATH={q(tc.verdi_home + '/share/PLI/VCS/linux64')}:$LD_LIBRARY_PATH
timeout -k 10 {int(timeout_s)} {q(rd + '/simv')} {pargs} {ucli} -l {q(rd + '/' + log_name)}
echo SIMV_RC=$?
"""
    return run_script(script, host=tc.host, timeout_s=timeout_s + 60, max_output=4000)


def _verdi_check(fsdb: str, hier: str, tc: SynopsysToolchain,
                 timeout_s: int = 300) -> Dict[str, Any]:
    """Prove the FSDB loads in Verdi, then read its contents back.

    Two independent pieces of evidence, because neither alone is enough:

    1. ``verdi -ssf <fsdb> -batch`` exits 0 and its ``novas.log`` reports no
       load error.  This is the "Verdi opened it" half.
    2. ``fsdb2vcd`` (Verdi's own FSDB reader) converts the wave back to VCD.
       Counting ``$var``/``$scope`` in that VCD is the "what is inside it"
       half — a 0-signal FSDB would still pass check 1.

    Note ``verdi -batch -do`` does *not* work on V-2023.12: the help text says
    ``-script/-play <file>``, and ``-do`` is silently ignored ("no further
    commands to proceed").  ``-play`` executes the script but nWave's
    ``project``/``find`` commands are not in scope in batch, so the signal
    census comes from fsdb2vcd instead of Tcl.
    """
    q = shlex.quote
    tag = abs(hash(fsdb))
    tcl = "/tmp/gh_open_%s.tcl" % tag
    vcd = "/tmp/gh_wave_%s.vcd" % tag
    verdi_log = "/tmp/gh_verdi_%s.log" % tag
    script = f"""set +e
rm -f {q(vcd)} {q(verdi_log)}
printf 'puts "GH_OPEN"\\n' > {q(tcl)}
export VERDI_HOME={q(tc.verdi_home)}
export PATH={q(tc.verdi_home + '/bin')}:$PATH
export LD_LIBRARY_PATH={q(tc.verdi_home + '/share/PLI/VCS/linux64')}:$LD_LIBRARY_PATH
cd /tmp
timeout {int(timeout_s)} {q(tc.verdi_bin)} -ssf {q(fsdb)} -batch -script {q(tcl)} > {q(verdi_log)} 2>&1
echo VERDI_RC=$?
echo "--- verdi errors ---"
grep -iE "^Error|error:|cannot open|cannot load|Fatal" {q(verdi_log)} | head -5
timeout {int(timeout_s)} fsdb2vcd {q(fsdb)} -o {q(vcd)} > /tmp/gh_f2v_{tag}.log 2>&1
echo FSDB2VCD_RC=$?
if [ -f {q(vcd)} ]; then
  echo "SIGNALS=$(grep -c '^[$]var' {q(vcd)})"
  echo "SCOPES=$(grep -c '^[$]scope module' {q(vcd)})"
  echo "HIER_PRESENT=$(grep -c '^[$]scope module {hier} ' {q(vcd)})"
  echo "VCD_BYTES=$(stat -c %s {q(vcd)})"
else
  echo SIGNALS=0; echo SCOPES=0; echo HIER_PRESENT=0; echo VCD_BYTES=0
fi
rm -f {q(tcl)}
"""
    obs = run_script(script, host=tc.host, timeout_s=timeout_s * 2 + 120,
                     max_output=8000)
    out = obs.output

    def num(key: str) -> int:
        m = re.search(r"%s=(\d+)" % key, out)
        return int(m.group(1)) if m else 0

    verdi_rc = 0 if "VERDI_RC=0" in out else -1
    f2v_rc = 0 if "FSDB2VCD_RC=0" in out else -1
    signals, scopes = num("SIGNALS"), num("SCOPES")
    hier_present = num("HIER_PRESENT")
    ok = verdi_rc == 0 and f2v_rc == 0 and signals > 0 and hier_present > 0
    return {
        "ok": ok, "verdi_rc": verdi_rc, "fsdb2vcd_rc": f2v_rc,
        "signals": signals, "scopes": scopes, "hier_present": hier_present,
        "vcd_bytes": num("VCD_BYTES"), "output": out[-1200:],
    }


def run_plan(plan: Plan, *, release_dir: Optional[str] = None,
             host: Optional[SSHHost] = None, compile_timeout_s: int = 1800,
             sim_timeout_s: int = 600) -> Dict[str, Any]:
    """Sync, compile once, run every stimulus set, verify the wave, release."""
    host = host or SSHHost()
    tc = SynopsysToolchain(host=host)

    # 1. sync the design tree ------------------------------------------------
    members = plan.push or [plan.filelist, *plan.sources]
    blob = _tar_tree(plan.local_root, members)
    tgz = "/tmp/gh-%s.tgz" % plan.name
    pushed = push_bytes(blob, tgz, host=host)
    if pushed.returncode != 0:
        raise PlanError("push failed: %s" % pushed.output[-400:])
    extract = run_script(
        "mkdir -p %s && tar xzf %s -C %s && echo SYNC_OK" % (
            shlex.quote(plan.remote_root), shlex.quote(tgz), shlex.quote(plan.remote_root)),
        host=host, timeout_s=300,
    )
    if "SYNC_OK" not in extract.output:
        raise PlanError("extract failed: %s" % extract.output[-400:])

    # 2. compile once --------------------------------------------------------
    want_wave = plan.wave is not None
    comp = _compile(plan, tc, wave=want_wave, timeout_s=compile_timeout_s)
    crc = 0 if "COMPILE_RC=0" in comp.output else -1
    if crc != 0 or "SIMV_OK" not in comp.output:
        return {
            "plan": plan.name, "passed": False, "stage": "compile",
            "compile": {"rc": crc, "output": comp.output[-4000:]},
            "runs": [], "wave": None,
        }

    # 3. runs ----------------------------------------------------------------
    rows: List[Dict[str, Any]] = []
    for run in plan.runs:
        log_name = "sim_%s.log" % run.name
        obs = _simulate(plan, tc, run, log_name=log_name,
                        timeout_s=sim_timeout_s)
        text = obs.output
        kv = parse_summary(text)
        status = kv.get("status", "NONE")
        ok = (plan.expect in text) and (plan.reject not in text) and status != "NONE"
        rows.append({
            "name": run.name, "status": status, "ok": ok,
            "tasks": kv.get("tasks"), "pass": kv.get("pass"), "fail": kv.get("fail"),
            "lat_min": kv.get("lat_min"), "lat_avg": kv.get("lat_avg"),
            "lat_max": kv.get("lat_max"), "ld": kv.get("ld"),
            "rmse": kv.get("rmse"), "maxae": kv.get("maxae"), "mism": kv.get("mism"),
            "log": "%s/%s" % (plan.remote_dir, log_name),
            "summary_line": next((l.strip() for l in text.splitlines()
                                  if l.startswith("[SUMMARY]")), ""),
        })
    passed = all(r["ok"] for r in rows) if rows else True

    # 4. one FSDB, dumped at run time through UCLI ---------------------------
    wave: Optional[Dict[str, Any]] = None
    if plan.wave is not None:
        q = shlex.quote
        fsdb = "%s/%s.fsdb" % (plan.remote_dir, plan.top)
        do = "fsdb.do"
        do_body = "fsdbDumpfile %s\nfsdbDumpvars 0 %s\nrun\n" % (fsdb, plan.fsdb_hier)
        setup = run_script(
            "cat > %s <<'__DO__'\n%s__DO__\necho DO_OK" % (q("%s/%s" % (plan.remote_dir, do)), do_body),
            host=host, timeout_s=120,
        )
        if "DO_OK" in setup.output:
            _simulate(plan, tc, plan.wave, log_name="sim_wave.log",
                      ucli_do=do, timeout_s=sim_timeout_s)
        check = _verdi_check(fsdb, plan.fsdb_hier, tc)
        wave = {"fsdb": fsdb, "verdi": check, "ok": check["ok"]}
        if not check["ok"]:
            passed = False

    # 5. release -------------------------------------------------------------
    out_dir = Path(release_dir).resolve() if release_dir else \
        Path("obj") / ("simflow-" + plan.name)
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path = out_dir / "summary.csv"
    cols = ["name", "status", "tasks", "pass", "fail", "lat_min", "lat_avg",
            "lat_max", "ld", "rmse", "maxae", "mism"]
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

    pulled = _pull(
        ["%s/%s" % (plan.remote_dir, f) for f in _PULL]
        + ["%s/sim_%s.log" % (plan.remote_dir, r["name"]) for r in rows]
        + (["%s/%s.fsdb" % (plan.remote_dir, plan.top)] if wave else []),
        out_dir / "logs", host)

    release = {
        "vlsi.builtins": {"is_complete": bool(passed)},
        "sim": {
            "inputs": {"top_module": plan.top, "execute_sim": True},
            "outputs": {
                "waveforms": [w_["fsdb"] for w_ in [wave] if w_ and w_["ok"]],
                "saifs": [],
            },
        },
        "goalhammer.simflow": {
            "plan": plan.name, "top": plan.top, "remote_dir": plan.remote_dir,
            "compile_rc": crc, "runs": rows,
            "wave": wave, "passed": bool(passed),
            "artifacts": [str(csv_path), *pulled],
        },
    }
    rel_path = out_dir / "sim-output.json"
    rel_path.write_text(json.dumps(release, indent=2, ensure_ascii=False), encoding="utf-8")
    return {
        "plan": plan.name, "passed": bool(passed), "stage": "done",
        "compile": {"rc": crc}, "runs": rows, "wave": wave,
        "release": str(rel_path), "summary_csv": str(csv_path),
        "artifacts": [str(csv_path), *pulled],
        "remote_dir": plan.remote_dir,
    }


__all__ = ["Plan", "RunSpec", "PlanError", "load_plan", "parse_summary", "run_plan"]
