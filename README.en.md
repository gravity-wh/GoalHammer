# GoalHammer

A goal-driven digital IC design agent built on the UCB Hammer plugin ecosystem.

GoalHammer does not reimplement Hammer. It **inherits** Hammer's `HammerTool`,
`HammerTechnology` and `HammerLibrary` plugins, and adds three things Hammer deliberately
does not have:

1. a **goal** module (what the run is trying to achieve, in machine-readable form),
2. a **layered evaluator** (turns a flexible optimisation wish into staged, hard-gated
   checks), and
3. a **deterministic state machine** wrapped outside a very small bash-only agent loop.

## Why the activity set is fixed

Hammer already defines the activity vocabulary, and `vlsi.core.*` is the only place a
plugin is selected:

```yaml
vlsi.core:
  technology: "hammer.technology.nop"
  synthesis_tool: "hammer.synthesis.nop"
  par_tool: "hammer.par.nop"
  drc_tool: "hammer.drc.nop"
  lvs_tool: "hammer.lvs.nop"
  sim_tool: "hammer.sim.mocksim"
  power_tool: "hammer.power.nop"
  formal_tool: "hammer.formal.nop"
  timing_tool: "hammer.timing.nop"
```

GoalHammer pins exactly these eight activities —
`synthesis / par / drc / lvs / sim / power / formal / timing` — as its **activity layer**.
Anything that is not one of those eight is not an activity; it is either a *gate* over an
activity's output, or it does not belong in GoalHammer.

```text
                 goal.yaml  (+ goal schema validation)
                      |
        +-------------+-------------+
        |                           |
   state machine  <--- facts ---  evaluator
   (deterministic)                (8 activities + gates)
        |                           |
        +----------+----------------+
                   |
        goalhammer/activity/*  <-- inherits HammerTool
                   |
          hammer-vlsi (unchanged)
```

## Layers

| Module | Owns | Does **not** know |
|---|---|---|
| `goalhammer/activity` | the 8 activity names, their input/output IR keys, per-activity artifact contracts | the state machine, the goal |
| `goalhammer/eval` | one gate per activity, typed observations, no prose advice | how to fix anything |
| `goalhammer/state` | layer, transitions, counters, budget | how a command is built |
| `goalhammer/ir` | thin wrappers over Hammer's `*-output.json` release | Tcl, tools |
| `goalhammer/agent` | one bash action, linear messages (mini-swe style) | which layer it is in |

The size caps are deliberate and are part of the design, not an aspiration:
`agent` ≤ 200 lines, `state` ≤ 300 lines, `eval` ≤ 800 lines.

## Status

The Synopsys **simulation** backend is wired and verified end to end on the
`vm102-bridge` EDA host: VCS compiles, simulates, dumps an FSDB, Verdi opens it,
and the real `sim-output.json` release passes `gh eval`. See
[docs/EDA-BACKEND.md](docs/EDA-BACKEND.md).

Two shapes are supported: `gh sim` for a flat smoke test, and `gh simflow` for a
repo-shaped flow driven by a JSON plan (filelist + defines + plusargs, one
compile reused by many runs, FSDB through UCLI so the testbench stays untouched).
The first real baseline run — `attention/hw` ref, 6/6 categories — is recorded in
[docs/ATTENTION-BASELINE.md](docs/ATTENTION-BASELINE.md).

With sky130 + OpenROAD installed on vm102, `gh synth` also runs a **real
`hammer-vlsi` activity** (not the VCS wrapper): `synthesis` is wired and gated,
`par`/`drc`/`lvs` are the next three.  See
[docs/SKY130-SYNTH.md](docs/SKY130-SYNTH.md).

When the repo ships its own flow, use `gh repoflow` instead: it runs the repo's
`make` target (SMIC40 + Genus for `attention`), proves the pushed sources are
the ones it claims by sha1, and translates the repo's `metrics.csv` into a
Hammer-shaped release.  Baseline: [docs/ATTENTION-SYNTH-SM40.md](docs/ATTENTION-SYNTH-SM40.md)
(171 005 µm², WNS 0 @100 MHz, 40.55 mW, reproduced digit for digit).

Hammer itself (`hammer-vlsi` 1.2.0) is installed **on vm102**, not locally; the
Windows side reaches it through `goalhammer/platform/ssh.py`. Licensed on that
host: VCS + Verdi (simulation), Genus + Innovus 15.20 (synthesis / P&R).
