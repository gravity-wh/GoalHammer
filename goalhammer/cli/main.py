"""`gh` - GoalHammer's command line.

The CLI is deliberately boring and purely diagnostic at this stage.  Its job is
to let the skeleton be verified without an EDA tool:

    gh activities          # the eight pinned activities and their IR contracts
    gh goal <path>         # validate a goal file, print what it resolves to
    gh plan <goal>         # build every invocation the goal implies (dry run)
    gh nop <goal>          # same, but say whether hammer-vlsi can even start
    gh eval <obj_dir>      # run the gates over whatever releases exist
    gh doctor              # what is installed, what is missing

`plan` is the important one: it is the only command that can prove the three
layers agree (goal -> activities -> argv) without spending twenty minutes on a
synthesis run.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from goalhammer import __version__
from goalhammer.activity import ACTIVITIES, all_specs, spec_for
from goalhammer.activity.invocation import InvocationError, build_invocation, find_hammer
from goalhammer.eval import run_all, summarise
from goalhammer.goal import GoalError, load_goal
from goalhammer.project import Project, new_project


def _cmd_activities(args: argparse.Namespace) -> int:
    if args.json:
        print(json.dumps([s.as_dict() for s in all_specs()], indent=2, ensure_ascii=False))
        return 0
    print("%-10s %-28s %-22s %s" % ("activity", "selected by", "default plugin", "gates"))
    for s in all_specs():
        print("%-10s %-28s %-22s %s" % (s.name, s.selector_key, s.nop_plugin, ", ".join(s.gates) or "-"))
    return 0


def _cmd_goal(args: argparse.Namespace) -> int:
    goal = load_goal(args.path)
    data = goal.as_dict()
    data["hard_targets"] = [t.expr() for t in goal.hard_targets]
    data["soft_targets"] = [t.expr() for t in goal.soft_targets]
    print(json.dumps(data, indent=2, ensure_ascii=False))
    return 0


def _make_project(args: argparse.Namespace) -> Project:
    goal = load_goal(args.goal)
    root = Path(args.root).resolve() if args.root else Path(args.goal).resolve().parent
    extra: List[str] = list(args.config or [])
    kw: Dict[str, Any] = {"extra_configs": extra}
    if args.technology:
        kw["technology"] = args.technology
    if args.plugin:
        plugins: Dict[str, str] = {}
        for item in args.plugin:
            if "=" not in item:
                raise SystemExit("--plugin expects ACTIVITY=MODULE, got %r" % item)
            act, mod = item.split("=", 1)
            plugins[act.strip()] = mod.strip()
        kw["plugins"] = plugins
    if args.write:
        return new_project(root, goal, **kw)
    return Project(root=root, goal=goal, **kw)


def _cmd_plan(args: argparse.Namespace) -> int:
    proj = _make_project(args)
    out: List[Dict[str, Any]] = []
    for act in proj.goal.activities:
        inv = build_invocation(
            activity=act,
            project_configs=proj.project_configs(),
            obj_dir=str(proj.obj_dir),
            cwd=str(proj.design_root()),
            timeout_s=args.timeout,
        )
        out.append(inv.as_dict())
    if args.json:
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0
    print("# root: %s" % proj.root)
    print("# config: %s" % proj.config_path)
    for row in out:
        print()
        print("[%s] %s" % (row["activity"], row["command"]))
        print("  cwd:      %s" % row["cwd"])
        print("  obj_dir:  %s" % row["obj_dir"])
        print("  expected: %s" % ", ".join(row["expected_release"]) or "(nothing)")
    return 0


def _cmd_nop(args: argparse.Namespace) -> int:
    """Plan against Hammer's own no-op plugins, and report readiness."""
    args.write = True
    proj = _make_project(args)
    hammer = find_hammer()
    print("hammer-vlsi: %s" % (hammer or "NOT FOUND"))
    print("config:      %s" % proj.config_path)
    if hammer is None:
        print("\nhint: pip install -e '.[hammer]' (or pip install hammer-vlsi)")
    rc = _cmd_plan(args)
    if hammer is None:
        print("\nplanned %d invocation(s); not executed (hammer-vlsi missing)" % len(proj.goal.activities))
        return 0
    return rc


def _cmd_eval(args: argparse.Namespace) -> int:
    acts = tuple(args.activity) if args.activity else ACTIVITIES
    verdicts = run_all(args.obj_dir, acts)
    summary = summarise(verdicts)
    if args.json:
        print(json.dumps({a: [v.as_dict() for v in vs] for a, vs in verdicts.items()}, indent=2, ensure_ascii=False))
        return 0
    blocking_total = 0
    for a in acts:
        row = summary[a]
        mark = "OK " if not row["blocking"] else "BLK"
        blocking_total += len(row["blocking"])
        print("%s %-10s %s" % (mark, a, ", ".join("%s=%s" % (k, v) for k, v in row["states"].items())))
        for v in verdicts[a]:
            if v.blocking:
                print("      %-22s %-7s %s" % (v.gate, v.state, v.reason))
    print("\n%d blocking gate(s)" % blocking_total)
    return 0 if blocking_total == 0 else 1


def _cmd_eda(args: argparse.Namespace) -> int:
    """Probe the remote EDA host and the VCS/Verdi toolchain."""
    from goalhammer.platform.ssh import SSHHost
    from goalhammer.tool.synopsys import SynopsysToolchain

    host = SSHHost(alias=args.host) if args.host else SSHHost()
    tc = SynopsysToolchain(host=host)
    if args.action == "ssh":
        from goalhammer.platform.ssh import run_script
        obs = run_script("hostname; whoami; uname -m", host=host, timeout_s=30)
        print(obs.output.strip())
        return 0 if obs.returncode == 0 else 1
    if args.action == "config":
        print(json.dumps(tc.hammer_config(), indent=2, ensure_ascii=False))
        return 0
    info = tc.probe()
    if args.json:
        print(json.dumps(info, indent=2, ensure_ascii=False))
    else:
        print("host:    %s" % host.alias)
        print("vcs:     %s" % info["vcs_bin"])
        print("verdi:   %s" % info["verdi_bin"])
        print("version: %s" % info["version"])
        print("ok:      %s" % info["ok"])
        print()
        print(info["output"].strip())
    return 0 if info["ok"] else 1


def _cmd_sim(args: argparse.Namespace) -> int:
    """Compile+simulate a remote SV design with VCS and dump an FSDB wave."""
    from pathlib import Path
    from goalhammer.platform.ssh import SSHHost, run_script
    from goalhammer.tool.synopsys import SynopsysToolchain

    host = SSHHost(alias=args.host) if args.host else SSHHost()
    tc = SynopsysToolchain(host=host)
    local_files = [Path(p).resolve() for p in args.files]
    missing = [str(p) for p in local_files if not p.exists()]
    if missing:
        print("error: local file(s) not found: %s" % ", ".join(missing), file=sys.stderr)
        return 2
    import base64
    import shlex
    work = args.work_dir or "/root/gh-sim/%s" % args.tag
    q = shlex.quote
    # Push local sources to the remote host (base64, no shell quoting issues).
    for p in local_files:
        content = p.read_text(encoding="utf-8", errors="replace")
        blob = base64.b64encode(content.encode("utf-8")).decode("ascii")
        run_script(
            "mkdir -p %s && base64 -d > %s/%s <<'__DATA__'\n%s\n__DATA__\n" % (
                q(work), q(work), q(p.name), blob),
            host=host, timeout_s=60,
        )
    remote_files = ["%s/%s" % (work, p.name) for p in local_files]
    result = tc.compile_and_simulate(
        work_dir=work, top=args.top, files=remote_files,
        timescale=args.timescale, dump_fsdb=not args.no_wave,
        timeout_s=args.timeout,
    )
    print(json.dumps(result.as_dict(), indent=2, ensure_ascii=False))
    # Write the release in the local obj_dir so `gh eval` can consume real data.
    from goalhammer.ir import release_path
    obj_dir = Path(args.release_dir) if args.release_dir else Path(args.work_dir or ("obj-" + args.tag))
    obj_dir.mkdir(parents=True, exist_ok=True)
    rel = release_path(str(obj_dir), "sim")
    rel.write_text(json.dumps(result.to_release(args.top), indent=2, ensure_ascii=False),
                   encoding="utf-8")
    print("release: %s" % rel)
    return 0 if result.passed else 1


def _cmd_wave(args: argparse.Namespace) -> int:
    """Verify an FSDB wave on the EDA host using Verdi's fsdbqry reader."""
    import json
    from goalhammer.platform.ssh import SSHHost
    from goalhammer.tool.synopsys import SynopsysToolchain

    import re
    host = SSHHost(alias=args.host) if args.host else SSHHost()
    tc = SynopsysToolchain(host=host)
    fsdb = args.fsdb
    # Git Bash rewrites a leading '/root/...' into 'D:/.../root/...' before
    # Python sees argv.  Restore it so remote paths stay remote.
    m = re.match(r"^[A-Za-z]:/.*?(/root/.*)$", fsdb)
    if m:
        fsdb = m.group(1)
    info = tc.check_waveform(fsdb, top=args.top)
    if args.json:
        print(json.dumps(info, indent=2, ensure_ascii=False))
    else:
        print("fsdb:    %s" % info["fsdb"])
        print("scope:   %s" % info["scope"])
        print("ok:      %s" % info["ok"])
        if info.get("errors"):
            print("errors:  %s" % info["errors"])
        print(info["output"].strip())
    return 0 if info["ok"] else 1


def _cmd_synth(args: argparse.Namespace) -> int:
    """Execute a real hammer-vlsi activity (sky130 + yosys/openroad) on vm102."""
    from goalhammer.synth import SynthError, load_plan, run_synth

    plan = load_plan(args.plan)
    result = run_synth(plan, release_dir=args.release_dir, timeout_s=args.timeout)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result["passed"] else 1
    m = result["metrics"]
    print("# %s  activity=%s  top=%s  -> %s" % (
        plan.name, plan.activity, plan.top, result["remote_dir"]))
    print("hammer rc=%s  corner=%s  clock=%s" % (
        result["rc"], plan.corner_name, plan.clock_period))
    print("area   %s um^2   cells %s" % (m["area_um2"], m["cells"]))
    if m["area_unknown_cells"]:
        print("note    cells without area in .lib: %s" % ", ".join(m["area_unknown_cells"]))
    print("release: %s" % result["release"])
    print("artifacts: %d" % len(result["artifacts"]))
    if not result["passed"]:
        print("\n--- log tail ---")
        print(result["log_tail"])
    return 0 if result["passed"] else 1


def _cmd_repoflow(args: argparse.Namespace) -> int:
    """Execute the repository's own flow (make target) and shape its release."""
    from goalhammer.repoflow import RepoFlowError, load_plan, run_flow

    plan = load_plan(args.plan)
    result = run_flow(plan, release_dir=args.release_dir,
                      timeout_s=args.timeout or None)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result["passed"] else 1
    print("# %s  make %s %s -> %s" % (
        plan.name, plan.target,
        " ".join("%s=%s" % kv for kv in plan.make_vars.items()), result["remote_dir"]))
    if result["stage"] != "done":
        print("stage=%s" % result["stage"])
        print(result.get("log_tail", "")[-2000:])
        return 1
    v = result["metrics"] or {}
    print("make rc=%s  pvt=%s  clk=%s MHz" % (
        result["make_rc"], v.get("pvt"), v.get("clk_mhz")))
    print("area   %s um^2   cells %s   regs %s" % (
        v.get("area_um2"), v.get("cells"), v.get("regs")))
    print("timing WNS %s ns  TNS %s  fmax~%s MHz" % (
        v.get("wns_ns"), v.get("tns_ns"), v.get("fmax_mhz")))
    print("power  %s mW (dyn %s + leak %s)" % (
        v.get("power_mw"), v.get("dyn_mw"), v.get("leakage_mw")))
    print("release: %s" % result["release"])
    print("artifacts: %d" % len(result["artifacts"]))
    if not result["passed"]:
        print("\n--- log tail ---")
        print(result["log_tail"])
    return 0 if result["passed"] else 1


def _cmd_table2(args: argparse.Namespace) -> int:
    """Join sim + synthesis releases into 表2 (implementation / efficiency)."""
    from goalhammer.report.table2 import TableError, build, load_plan, to_markdown, write_csv

    try:
        plan = load_plan(args.plan)
        result = build(plan)
    except TableError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    md = to_markdown(result)
    if args.release_dir:
        out = Path(args.release_dir).resolve()
        out.mkdir(parents=True, exist_ok=True)
        (out / "table2.md").write_text(md, encoding="utf-8")
        write_csv(result, out / "table2.csv")
        md += "\nrelease: %s\n" % (out / "table2.md")
    if args.json:
        print(json.dumps({**result, "markdown": md}, indent=2, ensure_ascii=False))
    else:
        print(md, end="")
    return 0 if all(r["passed"] is not False for r in result["rows"]) else 1


def _cmd_table3(args: argparse.Namespace) -> int:
    """One controlled-variable pair: 表3 + the CV gates + the next-knob queue."""
    from goalhammer.evaluator.controlled import (
        ControlledError, load_pair, render_report, to_report)
    from goalhammer.report.table2 import TableError

    try:
        pair = load_pair(args.plan)
        report = render_report(pair)
    except (ControlledError, TableError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2
    if args.release_dir:
        out = Path(args.release_dir).resolve()
        out.mkdir(parents=True, exist_ok=True)
        (out / "table3.md").write_text(report, encoding="utf-8")
        report += "\nrelease: %s\n" % (out / "table3.md")
    print(report, end="" if report.endswith("\n") else "\n")
    return 0 if to_report(pair)["verdict"] else 1


def _cmd_simflow(args: argparse.Namespace) -> int:
    """Run a repo-shaped sim flow (filelist + defines + plusargs + FSDB)."""
    from goalhammer.simflow import PlanError, load_plan, run_plan

    plan = load_plan(args.plan)
    result = run_plan(plan, release_dir=args.release_dir, compile_timeout_s=args.timeout,
                      sim_timeout_s=args.sim_timeout)
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0 if result["passed"] else 1
    print("# %s  top=%s  -> %s" % (plan.name, plan.top, result["remote_dir"]))
    print("# compile rc=%s" % result["compile"]["rc"])
    if result["stage"] != "done":
        print(result["compile"].get("output", "")[-2000:])
        return 1
    print("%-10s %-6s %-7s %-8s %-9s %-9s %s" % (
        "run", "status", "tasks", "lat", "rmse", "max|e|", "mism"))
    for r in result["runs"]:
        print("%-10s %-6s %-7s %-8s %-9s %-9s %s" % (
            r["name"], r["status"], r["tasks"], r["lat_min"], r["rmse"],
            r["maxae"], r["mism"]))
    if result["wave"]:
        v = result["wave"]["verdi"]
        print("\nwave: %s  verdi_rc=%s signals=%s" % (
            result["wave"]["fsdb"], v["verdi_rc"], v["signals"]))
    print("release: %s" % result["release"])
    print("%d/%d run(s) passed" % (sum(1 for r in result["runs"] if r["ok"]),
                                   len(result["runs"])))
    return 0 if result["passed"] else 1


def _cmd_doctor(args: argparse.Namespace) -> int:
    import importlib.util

    rows = [
        ("python", sys.version.split()[0]),
        ("goalhammer", __version__),
        ("hammer-vlsi (bin)", find_hammer() or "missing"),
        ("python module hammer", "present" if importlib.util.find_spec("hammer") else "missing"),
        ("python module pydantic", "present" if importlib.util.find_spec("pydantic") else "missing"),
        ("python module yaml", "present" if importlib.util.find_spec("yaml") else "missing"),
    ]
    for k, v in rows:
        print("%-24s %s" % (k, v))
    # The EDA backend lives on vm102, so local hammer-vlsi absence is not a
    # blocker: probe the remote host before declaring the project unusable.
    from goalhammer.platform.ssh import SSHHost
    from goalhammer.tool.synopsys import SynopsysToolchain
    try:
        remote = SynopsysToolchain(host=SSHHost()).probe(timeout_s=30)
    except Exception as exc:  # noqa: BLE001 - doctor must never crash
        remote = {"ok": False, "output": "%s: %s" % (type(exc).__name__, exc)}
    print("%-24s %s" % ("remote EDA (vm102)", "reachable" if remote.get("ok") else "unreachable"))
    print("%-24s %s" % ("VCS / Verdi", "present" if remote.get("ok") else "missing"))
    ok = bool(remote.get("ok"))
    print("\n%s" % ("ready to run EDA on vm102" if ok else "EDA backend not reachable"))
    return 0 if ok else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="gh", description="GoalHammer - goal-driven digital IC agent")
    p.add_argument("--version", action="version", version="goalhammer %s" % __version__)
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("activities", help="list the eight Hammer activities")
    a.add_argument("--json", action="store_true")
    a.set_defaults(fn=_cmd_activities)

    g = sub.add_parser("goal", help="validate and print a goal file")
    g.add_argument("path")
    g.set_defaults(fn=_cmd_goal)

    def add_project_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("goal", help="path to goal.yaml")
        sp.add_argument("--root", default="", help="run root (default: goal file's directory)")
        sp.add_argument("--config", action="append", default=[], help="extra -p config, repeatable")
        sp.add_argument("--technology", default="", help="technology plugin module path")
        sp.add_argument("--plugin", action="append", default=[], help="ACTIVITY=MODULE, repeatable")
        sp.add_argument("--timeout", type=int, default=3600)
        sp.add_argument("--json", action="store_true")

    pl = sub.add_parser("plan", help="build the invocations a goal implies (dry run)")
    add_project_args(pl)
    pl.add_argument("--write", action="store_true", help="also write gh-config.yml")
    pl.set_defaults(fn=_cmd_plan)

    n = sub.add_parser("nop", help="plan against Hammer's nop plugins and report readiness")
    add_project_args(n)
    n.set_defaults(fn=_cmd_nop)

    e = sub.add_parser("eval", help="run the gates over the releases in obj_dir")
    e.add_argument("obj_dir")
    e.add_argument("--activity", action="append", default=[], choices=list(ACTIVITIES))
    e.add_argument("--json", action="store_true")
    e.set_defaults(fn=_cmd_eval)

    ed = sub.add_parser("eda", help="probe the remote EDA host (SSH + VCS/Verdi)")
    ed.add_argument("action", choices=["probe", "ssh", "config"], nargs="?", default="probe")
    ed.add_argument("--host", default="", help="ssh config alias (default: vm102-bridge)")
    ed.add_argument("--json", action="store_true")
    ed.set_defaults(fn=_cmd_eda)

    sm = sub.add_parser("sim", help="compile+simulate SV on the EDA host with VCS")
    sm.add_argument("files", nargs="+", help="local SV source files (pushed to the host)")
    sm.add_argument("--top", default="tb_counter")
    sm.add_argument("--tag", default="smoke")
    sm.add_argument("--work-dir", default="", help="remote work dir (default /root/gh-sim/<tag>)")
    sm.add_argument("--timescale", default="1ns/1ps")
    sm.add_argument("--timeout", type=int, default=1800)
    sm.add_argument("--host", default="", help="ssh config alias (default: vm102-bridge)")
    sm.add_argument("--no-wave", action="store_true", help="skip fsdb dump")
    sm.add_argument("--release-dir", default="", help="local obj_dir for sim-output.json")
    sm.add_argument("--json", action="store_true")
    sm.set_defaults(fn=_cmd_sim)

    wv = sub.add_parser("wave", help="verify an FSDB wave with Verdi's fsdbqry")
    wv.add_argument("fsdb", help="path to .fsdb on the EDA host")
    wv.add_argument("--top", default="*", help="DUT scope to count signals under")
    wv.add_argument("--host", default="", help="ssh config alias (default: vm102-bridge)")
    wv.add_argument("--json", action="store_true")
    wv.set_defaults(fn=_cmd_wave)

    sf = sub.add_parser("simflow", help="run a plan-driven repo sim flow (filelist+defines+FSDB)")
    sf.add_argument("plan", help="path to the sim plan JSON")
    sf.add_argument("--release-dir", default="", help="local obj_dir for sim-output.json")
    sf.add_argument("--timeout", type=int, default=1800, help="compile timeout (s)")
    sf.add_argument("--sim-timeout", type=int, default=600, help="per-run timeout (s)")
    sf.add_argument("--json", action="store_true")
    sf.set_defaults(fn=_cmd_simflow)

    sy = sub.add_parser("synth", help="run a real hammer-vlsi activity (sky130) on the EDA host")
    sy.add_argument("plan", help="path to the synthesis plan JSON")
    sy.add_argument("--release-dir", default="", help="local obj_dir for synthesis-output.json")
    sy.add_argument("--timeout", type=int, default=1800, help="hammer-vlsi timeout (s)")
    sy.add_argument("--json", action="store_true")
    sy.set_defaults(fn=_cmd_synth)

    rf = sub.add_parser("repoflow", help="run a repo's own make flow on the EDA host")
    rf.add_argument("plan", help="path to the repo-flow plan JSON")
    rf.add_argument("--release-dir", default="", help="local obj_dir for <activity>-output.json")
    rf.add_argument("--timeout", type=int, default=0, help="override plan timeout (s)")
    rf.add_argument("--json", action="store_true")
    rf.set_defaults(fn=_cmd_repoflow)

    t2 = sub.add_parser("table2", help="join sim + synthesis releases into 表2")
    t2.add_argument("plan", help="path to the table2 plan JSON")
    t2.add_argument("--release-dir", default="", help="local obj_dir for table2.md/.csv")
    t2.add_argument("--json", action="store_true")
    t2.set_defaults(fn=_cmd_table2)

    t3 = sub.add_parser("table3", help="controlled-variable pair -> 表3 + CV gates + next knob")
    t3.add_argument("plan", help="path to the table3 plan JSON")
    t3.add_argument("--release-dir", default="", help="local obj_dir for table3.md")
    t3.set_defaults(fn=_cmd_table3)

    d = sub.add_parser("doctor", help="report what is installed")
    d.set_defaults(fn=_cmd_doctor)
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.fn(args))
    except (GoalError, InvocationError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
