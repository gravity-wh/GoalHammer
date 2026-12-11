# GoalHammer × vm102 EDA 后端对接

> 状态：已跑通（2026-12-10）。VCS 编译/仿真 + FSDB 波形 + Verdi 打开，全链路端到端验证通过。

---

## 1.  Topology

```
 Windows (authoring)                  vm102 = wang (CentOS 7.9, PVE VM 102)
 ───────────────────                  ─────────────────────────────────────
 GoalHammer (Python 3.13)             /root/eda-venvs/hammer  (Python 3.11)
   goalhammer/cli/main.py  ──ssh──▶     hammer-vlsi 1.2.0  (hammer.sim.vcs)
   goalhammer/platform/ssh.py          VCS  V-2023.12-SP2
   goalhammer/tool/synopsys.py         Verdi V-2023.12-SP2 + license
   goalhammer/ir  ← sim-output.json    /root/gh-sim/<tag>/
```

Everything that touches an EDA binary runs **on vm102** via `ssh vm102-bridge`.
The Windows side only encodes argv, ships source files, and reads structured
results back.  This avoids the (impossible) task of running Synopsys binaries
on Windows.

---

## 2.  SSH

`~/.ssh/config` already has the working entry:

```
Host vm102-bridge
    HostName 192.168.5.202
    User root
    IdentityFile ~/.ssh/id_ed25519_vm102
    IdentitiesOnly yes
    StrictHostKeyChecking no
    UserKnownHostsFile ~/.ssh/known_hosts_vm102
```

Reachability goes over Tailscale (`100.93.158.31` → `pve-v100` 100.97.208.57 →
VM LAN 192.168.5.202).  If a probe times out, check `tailscale status` first —
a fresh Tailscale route can take a few seconds to establish.

`goalhammer/platform/ssh.py` wraps every command in:

```
bash -lc "base64 -d <<'__GH__' | bash -s
<base64 of the script>
__GH__"
```

so `$P`, `*` and nested quotes survive Windows bash → ssh → remote login shell.
The remote side needs only bash, coreutils and base64.

---

## 3.  Installed software on vm102

| Component | Path | Notes |
|---|---|---|
| Hammer venv | `/root/eda-venvs/hammer` | Python 3.11.13, isolated — **do not** install into `tpu` env (pydantic conflict with litellm) |
| hammer-vlsi | 1.2.0 (PyPI) | modules at `.../site-packages/hammer/`; CLI `bin/hammer-vlsi` |
| VCS | `/root/synopsys_apps/vcs/vcs/V-2023.12-SP2/bin/vcs` | `vcs -ID` verified |
| Verdi | `/root/synopsys_apps/verdi/verdi/V-2023.12-SP2/bin/verdi` | wrapper script; `verdi -ver` verified |
| Verdi PLI tab | `.../verdi/V-2023.12-SP2/share/PLI/VCS/linux64/verdi.tab` | required for FSDB dumping |
| License | `SNPSLMD_LICENSE_FILE=/root/synopsys_apps/scl/2021.03/Synopsys.dat` | set in login shell |

Only VCS + Verdi are installed/licensed on this host.  `dc_shell`, `pt_shell`,
`formality`, `icc*` are **absent** — synthesis/timing/formal activities cannot
be backed by Synopsys here.

---

## 4.  Why a tool wrapper instead of only raw `hammer-vlsi`

`hammer.sim.vcs` is part of the hammer-vlsi package, but its defaults assume

```
${synopsys_home}/vcs/${version}/bin/vcs
${synopsys_home}/verdi/${version}
```

vm102 instead has VCS and Verdi under two different roots, so
`goalhammer/tool/synopsys.py` emits explicit `vcs_bin` / `vcs_home` /
`verdi_home` overrides.  The wrapper also owns the two hard-won details:

1. **FSDB dumping**: VCS 2023.12 needs `-debug_access+all -P <verdi.tab>`
   *and* the testbench must call `$fsdbDumpvars` (guarded by `+define+FSDB_DUMP`).
   `+fsdb` alone silently produces no waveform — rc is still 0.
2. **Pass/fail**: VCS exits 0 even when the testbench prints `TEST_FAIL`.
   The wrapper scans for `TEST_PASS` / `TEST_FAIL` instead of trusting rc.

---

## 5.  Commands

```bash
# Probe SSH + tools (no simulation)
python -m goalhammer.cli.main eda probe
python -m goalhammer.cli.main eda config        # show the hammer.sim.vcs -p fragment

# End-to-end: push sources, VCS compile+simulate, dump FSDB, write release
python -m goalhammer.cli.main sim \
    examples/vcs-sim/counter.sv examples/vcs-sim/tb_counter.sv \
    --top tb_counter --tag smoke --release-dir obj/vcs-smoke

# Verify the FSDB opens in Verdi batch
python -m goalhammer.cli.main wave /root/gh-sim/smoke/tb_counter.fsdb --top tb_counter

# Read the real release through the evaluator
python -m goalhammer.cli.main eval obj/vcs-smoke --activity sim

# Repo-shaped flow (filelist + defines + plusargs + FSDB), one compile many runs
python -m goalhammer.cli.main simflow examples/attn-baseline/plan.json \
    --release-dir obj/attn-baseline
```

Observed on 2026-12-10:

```
gh eda probe  → ok=True, VCS/Verdi V-2023.12-SP2, license present
gh sim        → compile_rc=0, simulate_rc=0, TEST_PASS, fsdb_ok=True, passed=True
                release: obj/vcs-smoke/sim-output.json
gh wave       → Verdi opens the FSDB, RC=0, no load errors
gh eval       → OK  sim  sim.release=pass, sim.pass=pass    (0 blocking gates)
pytest tests  → 32 passed
```

---

## 6.  Known rough edges

* `gh sim` recompiles from scratch each time (~60–150 s).  Fine for a smoke
  test; a cached compile step would be the next optimisation.
* `hammer-vlsi` itself is installed and importable, but the end-to-end run
  currently calls VCS through the wrapper, not through a
  `hammer-vlsi sim -p config.yml` invocation.  The wrapper produces a Hammer-
  shaped `sim-output.json` that the evaluator consumes.  Wiring the actual
  Hammer driver call is the natural next step once a PDK plugin exists.
* Git Bash rewrites a leading `/root/...` CLI argument into
  `D:/.../root/...`; `gh wave` restores it.  Other path arguments may need the
  same treatment.

---

## 7.  Plan-driven repo simulations (`gh simflow`)

`gh sim` is the smoke-test shape: a few flat files, one run, `TEST_PASS`.
A design repo is not that shape.  `gh simflow` runs a **JSON plan** instead:

```json
{
  "name": "attn-ref-baseline",
  "local_root": "I:/Nano-IC-agent/attention/hw",
  "remote_root": "/root/gh-attn",
  "push": ["Makefile", "config", "rtl", "tb"],
  "top": "tb_attn",
  "filelist": "rtl/ref/filelist.f",
  "sources": ["tb/common/attn_tb_pkg.sv", "tb/sys/tb_attn.sv"],
  "defines": ["DUT=top_ref", "DUT_NAME=\"top_ref\"", "ATTN_QB=16", "ATTN_QF=13", "ATTN_LUT=4"],
  "pvalues": ["tb_attn.CLK_MHZ=100"],
  "fsdb_hier": "tb_attn",
  "expect": "status=PASS",
  "reject": "status=FAIL",
  "runs": [{"name": "random", "plusargs": ["+VECDIR=tb/vectors/s20260101", "+CFG=qb16qf13", "+CAT=random", "+N=2"]}],
  "wave": {"name": "wave-random", "plusargs": ["+VECDIR=tb/vectors/s20260101", "+CFG=qb16qf13", "+CAT=random", "+N=1"]}
}
```

What one invocation does:

1. **sync** — tar.gz of the `push` members, shipped on stdin (argv has length
   limits that fail silently), extracted at `remote_root`;
2. **compile once** — `vcs -f <filelist>` with defines/pvalues, cwd =
   `remote_root`, so relative `+incdir+` lines resolve;
3. **run N stimulus sets** against that one `simv`;
4. **one FSDB** through UCLI (`-ucli -do`), so the testbench needs no
   `$fsdbDumpvars` and the baseline keeps the repo unmodified;
5. **verify the wave** — `verdi -ssf ... -batch` (RC + error scan) *plus*
   `fsdb2vcd` census (signal count, hierarchy present).  fsdb2vcd is the
   decisive half: a zero-signal FSDB also passes the Verdi load check;
6. **release** — `sim-output.json` (Hammer shape, `gh eval` reads it),
   `summary.csv`, and logs/FSDB pulled back with scp.

Verdict rule: `expect` present and `reject` absent **and** a `[SUMMARY]` line
was parsed.  Exit codes are never trusted — VCS returns 0 after `$finish`
even for a failing testbench.

### Verdi batch quirks found on V-2023.12

| Attempt | Result |
|---|---|
| `verdi -batch -do file` | do file **silently not executed**, RC=0, "no further commands" |
| `verdi -batch -play file` | executes it; but nWave `project`/`find signal` are **invalid command name** in batch |
| `verdi -ssf <fsdb> -batch -script file` | loads the FSDB cleanly — this is what `simflow` uses |
| `fsdb2vcd <fsdb> -o out.vcd` | works; gives signal/scope census |

First end-to-end baseline: [ATTENTION-BASELINE.md](ATTENTION-BASELINE.md)
(6/6 categories, 12/12 tasks, 131-signal FSDB, 0 blocking gates).

---

## 8.  Real Hammer execution (`gh synth`)

`gh plan` builds argv; `gh synth` executes it through `hammer-vlsi` on vm102 with
the sky130 + OpenROAD toolchain (`/opt/PDKs/sky130-openroad`).  One plan file per
design, same idea as `simflow`: the config is generated, not hand-maintained.

```bash
python -m goalhammer.cli.main synth examples/sky130-synth/plan.json \
    --release-dir obj/sky130-counter
python -m goalhammer.cli.main eval  obj/sky130-counter --activity synthesis
```

Verified 2026-12-10: `counter` → `hammer rc=0`, 92.5888 µm² combinational,
22 cells, `gh eval` reports `synthesis.release=pass, syn.ppa_present=pass`,
0 blocking gates.  Details and the open caveats (8 unmapped enable-flops,
attention RTL not yosys-parsable) are in [SKY130-SYNTH.md](SKY130-SYNTH.md).

Five Hammer-1.2 facts the runner encodes, each one learned by hitting it:

| Fact | Failure mode if ignored |
|---|---|
| `synthesis.inputs.{top_module,input_files}`, not `vlsi.inputs.*` | silently "Top module not specified" |
| clock `period` needs units **and** `uncertainty` | `TypeError` / `AssertionError` |
| MMMC `type` is `setup`/`hold`/`extra`; the corner **name** is `tt_025C_1v80` | `Invalid MMMC corner type` |
| `technology.sky130.sram22_sky130_macros` + `sram_parameters` pre-compile the whole SRAM cache, which has no `tt_025C_1v80` | run dies before synthesis |
| output JSON uses **flat dotted keys**; yosys fills `outputs.sdc` while par/eval read `outputs.output_sdc` | empty release → false "no SDC" gate |

Technologies still unwired: `par` / `drc` / `lvs` (openroad, klayout, netgen are
installed but no plan has been run through them yet), and `power` / `timing` /
`formal` (no tool on this host).

## The repository's own flow: `gh repoflow`

`gh synth` drives tools directly, which is right when the repo has no flow of
its own.  `attention` does: `Makefile` + `flow/synth/run_syn.sh` +
`config/pdk.mk` already encode the corner→`.lib` mapping, the `PHYS` area
source, and the `+define+`-in-filelist rule.  Re-deriving any of that here
would fork the truth, so `gh repoflow` runs `make <target>` and only adds what
the repo cannot do for itself: a sha1-verified push, marker-based verdicts
(`[syn] DONE` / `[syn] FATAL`, because a caught Tcl error still exits 0), and a
`metrics.csv` → `synthesis.outputs.*` translation.

```bash
python -m goalhammer.cli.main repoflow examples/attn-synth-sm40/plan.json \
    --release-dir obj/attn-syn-sm40
```

Verified 2026-12-10 on SMIC40 (`SC9MC`, tt, 100 MHz): 171 005 µm², 57 690 cells,
WNS 0, 40.55 mW, 21 min.  Second run reproduced every digit.  Report:
[ATTENTION-SYNTH-SM40.md](ATTENTION-SYNTH-SM40.md).
