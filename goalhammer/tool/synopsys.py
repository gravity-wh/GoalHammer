"""Synopsys VCS + Verdi toolchain on the remote EDA host.

Hammer's `hammer.sim.vcs` plugin expects a Synopsys install laid out as
`${synopsys_home}/vcs/${version}/bin/vcs`.  vm102 is not laid out that way:

    VCS   /root/synopsys_apps/vcs/vcs/V-2023.12-SP2/bin/vcs
    Verdi /root/synopsys_apps/verdi/verdi/V-2023.12-SP2/bin/verdi

So we pass explicit `vcs_bin` / `vcs_home` / `verdi_home` overrides instead of
trying to guess a common `synopsys_home`.  The version string is kept as the
key Hammer uses for lookups (`sim.vcs.version`).
"""

from __future__ import annotations

import json
import shlex
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence

from goalhammer.platform.ssh import SSHHost, run_script, run_ssh

VERSION = "V-2023.12-SP2"
VCS_HOME = "/root/synopsys_apps/vcs/vcs/%s" % VERSION
VERDI_HOME = "/root/synopsys_apps/verdi/verdi/%s" % VERSION
VCS_BIN = VCS_HOME + "/bin/vcs"
VERDI_BIN = VERDI_HOME + "/bin/verdi"


@dataclass(frozen=True)
class VCSResult:
    """Outcome of one VCS compile+simulate run."""

    work_dir: str
    """Remote directory the run used (inside the EDA host)."""
    compile_rc: int
    simulate_rc: int
    compile_log: str
    simulate_log: str
    waveforms: List[str] = field(default_factory=list)
    fsdb_ok: bool = False
    passed: bool = False
    note: str = ""

    def as_dict(self) -> Dict[str, Any]:
        return {
            "work_dir": self.work_dir,
            "compile_rc": self.compile_rc,
            "simulate_rc": self.simulate_rc,
            "waveforms": list(self.waveforms),
            "fsdb_ok": self.fsdb_ok,
            "passed": self.passed,
            "note": self.note,
        }

    def to_release(self, top: str) -> Dict[str, Any]:
        """Render as the Hammer `sim-output.json` release shape.

        This is the contract `goalhammer.eval._sim_pass` reads: a non-empty
        `sim.outputs.waveforms` list.  `is_complete` is only true when the run
        actually passed, so a failed sim never masquerades as a release.
        """
        return {
            "vlsi.builtins": {"is_complete": self.passed},
            "sim": {
                "inputs": {"top_module": top, "execute_sim": True},
                "outputs": {
                    "waveforms": list(self.waveforms),
                    "saifs": [],
                },
            },
            "goalhammer.vcs": self.as_dict(),
        }


class SynopsysToolchain:
    """Probe and drive VCS/Verdi on one :class:`SSHHost`."""

    def __init__(self, host: SSHHost | None = None, *, version: str = VERSION,
                 vcs_home: str = VCS_HOME, verdi_home: str = VERDI_HOME):
        self.host = host or SSHHost()
        self.version = version
        self.vcs_home = vcs_home
        self.verdi_home = verdi_home
        self.vcs_bin = vcs_home + "/bin/vcs"
        self.verdi_bin = verdi_home + "/bin/verdi"

    # -- facts ---------------------------------------------------------
    def probe(self, timeout_s: int = 120) -> Dict[str, Any]:
        """One round trip: binaries, versions, license, and fsdb plugin."""
        q = shlex.quote
        script = f"""set +e
echo "--- binaries ---"
for p in {q(self.vcs_bin)} {q(self.verdi_bin)}; do
  if [ -x "$p" ]; then echo "OK $p $(stat -c %s "$p")"; else echo "MISS $p"; fi
done
echo "--- vcs version ---"
{q(self.vcs_bin)} -ID 2>&1 | grep -m1 'Compiler version'
echo "--- verdi version ---"
{q(self.verdi_bin)} -ver 2>&1 | grep -m1 'Version'
echo "--- license ---"
echo "SNPSLMD_LICENSE_FILE=${{SNPSLMD_LICENSE_FILE:-UNSET}}"
echo "--- fsdb tab file ---"
ls {q(self.verdi_home)}/etc/ncverdi.tab {q(self.verdi_home)}/etc/ld.so 2>/dev/null || true
"""
        obs = run_script(script, host=self.host, timeout_s=timeout_s)
        text = obs.output
        ok = ("OK " + self.vcs_bin) in text and ("OK " + self.verdi_bin) in text \
            and "UNSET" not in text
        return {
            "ok": ok and obs.returncode == 0,
            "vcs_bin": self.vcs_bin,
            "verdi_bin": self.verdi_bin,
            "version": self.version,
            "output": text,
            "returncode": obs.returncode,
        }

    def check_waveform(self, fsdb_path: str, top: str = "",
                       timeout_s: int = 180) -> Dict[str, Any]:
        """Open the FSDB in Verdi batch mode and check it loads cleanly.

        `fsdbqry` rejects the "streamlined" FSDB header VCS writes here, so the
        reliable reader is Verdi itself.  The evidence is: Verdi exits 0 after
        opening the wave, and its compiler log reports no FSDB load error.
        A do script with `quit -force` is required because batch mode otherwise
        waits forever; its `puts` output is not on stdout, so we don't rely on it.
        """
        q = shlex.quote
        verdi = self.verdi_bin
        scope = top or "*"
        tag = abs(hash(fsdb_path))
        do_file = "/tmp/gh_wave_check_%s.do" % tag
        verdi_log = "/tmp/gh_wave_novas_%s.log" % tag
        tcl = (
            "project OpenFSDB %s\n" % fsdb_path
            + "if {[llen [find signal /%s/*]] > 0} { puts \"GH_SCOPE_PRESENT\" }\n" % scope
            + "quit -force\n"
        )
        script = f"""set +e
rm -f {q(verdi_log)}
cat > {q(do_file)} <<'__DO__'
{tcl}__DO__
export VERDI_HOME={q(self.verdi_home)}
export PATH={q(self.verdi_home + '/bin')}:$PATH
export LD_LIBRARY_PATH={q(self.verdi_home + '/share/PLI/VCS/linux64')}:$LD_LIBRARY_PATH
cd /tmp
timeout {int(timeout_s)} {q(verdi)} -batch -ssv -do {q(do_file)} 2>&1 | tail -25
echo VERDI_RC=${{PIPESTATUS[0]}}
cp /root/verdiLog/novas.log {q(verdi_log)} 2>/dev/null || true
echo "--- novas.log errors ---"
grep -iE "error|cannot|fail" {q(verdi_log)} 2>/dev/null | tail -10 || echo NO_LOG_ERRORS
rm -f {q(do_file)}
"""
        obs = run_script(script, host=self.host, timeout_s=timeout_s + 30,
                         max_output=20000)
        out = obs.output
        rc = 0 if "VERDI_RC=0" in out else -1
        errors = ""
        marker = out.find("--- novas.log errors ---")
        if marker >= 0:
            errors = out[marker + len("--- novas.log errors ---"):].strip()
        clean = "NO_LOG_ERRORS" in errors or not errors
        return {
            "ok": rc == 0 and clean,
            "fsdb": fsdb_path,
            "scope": scope,
            "errors": errors,
            "rc": rc,
            "output": out,
        }

    def hammer_config(self) -> Dict[str, Any]:
        """The `-p` config fragment for `hammer.sim.vcs` on this host."""
        return {
            "vlsi.core": {"sim_tool": "hammer.sim.vcs"},
            "sim.vcs": {
                "version": self.version,
                "vcs_bin": self.vcs_bin,
                "vcs_bin_meta": "lazysubst",
                "vcs_home": self.vcs_home,
                "vcs_home_meta": "lazysubst",
                "verdi_home": self.verdi_home,
                "verdi_home_meta": "lazysubst",
            },
            "synopsys": {
                "synopsys_home": "/root/synopsys_apps",
                "SNPSLMD_LICENSE_FILE": "/root/synopsys_apps/scl/2021.03/Synopsys.dat",
            },
        }

    # -- run -----------------------------------------------------------
    def compile_and_simulate(
        self,
        *,
        work_dir: str,
        top: str,
        files: Sequence[str],
        timescale: str = "1ns/1ps",
        plusargs: Sequence[str] = (),
        defines: Sequence[str] = (),
        dump_fsdb: bool = True,
        timeout_s: int = 1800,
    ) -> VCSResult:
        """Compile with VCS, then run simv, optionally dumping an FSDB wave.

        `files`, `top` and `work_dir` are paths on the remote host.  The
        compile uses `-full64 -sverilog +v2k` and writes into `work_dir`; the
        simulator binary is `<work_dir>/simv`.  FSDB dumping needs the Verdi
        tab file on LD_LIBRARY_PATH, so the run inherits the login shell's
        `VERDI_HOME`.
        """
        q = shlex.quote
        srcs = " ".join(q(f) for f in files)
        all_defines = list(defines) + (["FSDB_DUMP"] if dump_fsdb else [])
        defs = " ".join("+define+" + d for d in all_defines)
        pargs = " ".join(q(p) for p in plusargs)
        fsdb = "+fsdb" if dump_fsdb else ""
        wave = "%s/%s.fsdb" % (work_dir, top)
        # Verdi's VCS PLI tab is required for $fsdbDump* / +fsdb.  Without it
        # VCS compiles and simulates fine but silently writes no waveform.
        pli_tab = "%s/share/PLI/VCS/linux64/verdi.tab" % self.verdi_home
        # VCS 2023.12 uses the acc+=s:* entries in verdi.tab; the old
        # `-load novas` form no longer resolves.  -debug_access+all is what
        # the tab file's header asks for on this version.
        pli = "-debug_access+all -P %s +libext+.v+.sv" % q(pli_tab) if dump_fsdb else ""
        script = f"""set +e
set -o pipefail
mkdir -p {q(work_dir)} || exit 97
cd {q(work_dir)} || exit 97
export VERDI_HOME={q(self.verdi_home)}
export PATH={q(self.vcs_home + '/bin')}:{q(self.verdi_home + '/bin')}:$PATH
export LD_LIBRARY_PATH={q(self.verdi_home + '/share/PLI/VCS/linux64')}:$LD_LIBRARY_PATH
echo "=== VCS COMPILE ==="
{q(self.vcs_bin)} -full64 -sverilog +v2k -timescale={q(timescale)} \\
    -o {q(work_dir + '/simv')} -Mdir={q(work_dir + '/csrc')} \\
    {pli} {defs} {srcs} 2>&1 | tee {q(work_dir + '/compile.log')}
crc=${{PIPESTATUS[0]}}
echo "COMPILE_RC=$crc"
if [ "$crc" -ne 0 ]; then exit 0; fi
echo "=== VCS SIMULATE ==="
{q(work_dir + '/simv')} {fsdb} {pargs} 2>&1 | tee {q(work_dir + '/simulate.log')}
src=${{PIPESTATUS[0]}}
echo "SIMULATE_RC=$src"
echo "=== WAVEFORM ==="
if [ -f {q(wave)} ]; then echo "FSDB_OK $(stat -c %s {q(wave)})"; else echo "FSDB_MISS"; fi
exit 0
"""
        obs = run_script(script, host=self.host, timeout_s=timeout_s,
                         max_output=40000)
        out = obs.output
        def _rc(marker: str) -> int:
            for line in reversed(out.splitlines()):
                if line.startswith(marker + "="):
                    try:
                        return int(line.split("=", 1)[1].strip())
                    except ValueError:
                        return -1
            return -1
        crc, src = _rc("COMPILE_RC"), _rc("SIMULATE_RC")
        fsdb_ok = "FSDB_OK " in out
        waves = [wave] if fsdb_ok else []
        # rc==0 only means VCS exited normally; a failing testbench also exits
        # 0 after $finish.  The testbench's own TEST_PASS marker is the verdict.
        func_pass = "TEST_PASS" in out and "TEST_FAIL" not in out
        passed = crc == 0 and src == 0 and func_pass and (not dump_fsdb or fsdb_ok)
        if crc != 0:
            note = "VCS compile failed (rc=%d)" % crc
        elif src != 0:
            note = "simv failed (rc=%d)" % src
        elif not func_pass:
            note = "testbench reported failure (no TEST_PASS, or TEST_FAIL present)"
        elif dump_fsdb and not fsdb_ok:
            note = "simulation passed but no FSDB waveform was dumped"
        else:
            note = ""
        return VCSResult(
            work_dir=work_dir,
            compile_rc=crc, simulate_rc=src,
            compile_log=_section(out, "=== VCS COMPILE ===", "COMPILE_RC="),
            simulate_log=_rc_section(out, "=== VCS SIMULATE ===", "SIMULATE_RC="),
            waveforms=waves, fsdb_ok=fsdb_ok, passed=passed,
            note=note,
        )

    def check_verdi(self, fsdb_path: str, timeout_s: int = 300) -> Dict[str, Any]:
        """Ask Verdi to open an FSDB in batch and dump its signals.

        `verdi -batch -ssv` with a -do script proves the waveform is readable,
        which is stronger than just checking that the file exists.
        """
        q = shlex.quote
        do_file = fsdb_path + ".do"
        tcl = (
            "project OpenFSDB %s\n" % fsdb_path
            + "puts \"VERDI_SIGNALS=[llen [find signal / -]]\"\n"
            + "quit -force\n"
        )
        script = f"""set +e
cat > {q(do_file)} <<'__DO__'
{tcl}__DO__
export VERDI_HOME={q(self.verdi_home)}
export PATH={q(self.verdi_home + '/bin')}:$PATH
export LD_LIBRARY_PATH={q(self.verdi_home + '/bin')}:$LD_LIBRARY_PATH
{q(self.verdi_bin)} -batch -ssv -do {q(do_file)} 2>&1 | tail -40
echo VERDI_RC=${{PIPESTATUS[0]}}
"""
        obs = run_script(script, host=self.host, timeout_s=timeout_s,
                         max_output=20000)
        out = obs.output
        ok = "VERDI_RC=0" in out
        signals = ""
        for line in out.splitlines():
            if "VERDI_SIGNALS=" in line:
                signals = line.split("VERDI_SIGNALS=", 1)[1].strip()
        return {"ok": ok, "signals": signals, "output": out}


def _section(text: str, start: str, end: str) -> str:
    a = text.find(start)
    b = text.find(end, a + len(start)) if a >= 0 else -1
    if a < 0 or b < 0:
        return ""
    return text[a + len(start):b].strip()


def _rc_section(text: str, start: str, end: str) -> str:
    return _section(text, start, end)


__all__ = ["SynopsysToolchain", "VCSResult", "VERSION", "VCS_HOME", "VERDI_HOME"]
