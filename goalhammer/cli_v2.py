"""Unified `ghm` CLI entrypoint for GoalHammer v2/v3."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
from typing import List, Optional
import yaml

from goalhammer.configs.resolver import ResolvedIR
from goalhammer.core import (
    BudgetLedger,
    MiniSweKernel,
    PromptAssembler,
    SandboxRunner,
    StateMachineOrchestrator,
    WorktreeManager,
)
from goalhammer.evaluators.compressor import LogCompressor
from goalhammer.evaluators.gates_oss import build_default_oss_gates
from goalhammer.evaluators.pareto import ParetoRegistry
from goalhammer.evaluators.pipeline import HardEvaluatorPipeline
from goalhammer.exceptions import ConfigValidationError, GoalHammerError
from goalhammer.memory.distiller import OfflineSkillDistiller
from goalhammer.memory.skill_registry import SkillRegistry
from goalhammer.memory.trajectory import TrajectoryRecorder
from goalhammer.packs.loader import PackLoader
from goalhammer.packs.path_guard import PathGuard
from goalhammer.plugins.pdks import Asap7PdkPlugin, Nangate45PdkPlugin, Sky130HdPdkPlugin
from goalhammer.schemas.goal import GoalConfig, InvariantSpec, ObjectiveAxis
from goalhammer.schemas.pack import ProjectPackSpec
from goalhammer.schemas.pdk import TechSpec
from goalhammer.schemas.state import EvalDepth


def _default_goal() -> GoalConfig:
    return GoalConfig(
        goal_id="default",
        invariants=InvariantSpec(),
        objectives=[ObjectiveAxis(metric="fom", direction="maximize")],
    )


def _get_pdk(name: str) -> TechSpec:
    pdks = {
        "nangate45": Nangate45PdkPlugin,
        "sky130hd": Sky130HdPdkPlugin,
        "asap7": Asap7PdkPlugin,
    }
    if name not in pdks:
        raise ConfigValidationError(f"Unsupported PDK '{name}'. Choose from {sorted(pdks)}.")
    return pdks[name]().get_tech_spec()


def _load_goal(goal_path: str) -> GoalConfig:
    path = Path(goal_path)
    if not path.exists():
        raise ConfigValidationError(f"Goal file not found: {goal_path}")
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    return GoalConfig.model_validate(raw)


def _read_git_notes_pareto(worktree: str) -> List[dict]:
    proc = subprocess.run(
        ["git", "notes", "list"],
        cwd=worktree,
        capture_output=True,
        text=True,
        shell=False,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return []
    entries: List[dict] = []
    for line in proc.stdout.strip().splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        commit_hash = parts[1]
        show = subprocess.run(
            ["git", "notes", "show", commit_hash],
            cwd=worktree,
            capture_output=True,
            text=True,
            shell=False,
            check=False,
        )
        if show.returncode == 0:
            try:
                payload = json.loads(show.stdout)
                entries.append({"commit": commit_hash[:8], **payload})
            except json.JSONDecodeError:
                continue
    return entries


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ghm", description="GoalHammer CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Run full S0-S6 orchestration loop")
    p_run.add_argument("--pack", required=True, help="Pack directory or pack id under packs/")
    p_run.add_argument("--pdk", default="sky130hd")
    p_run.add_argument("--goal", required=True, help="Path to goal.yml")

    p_eval = sub.add_parser("eval", help="Run HardEvaluatorPipeline and print DiagnosticPayload JSON")
    p_eval.add_argument("--worktree", required=True)
    p_eval.add_argument("--depth", type=int, choices=[0, 1, 2, 3, 4], default=2)

    p_audit = sub.add_parser("audit", help="Run Yosys mutate preflight audit")
    p_audit.add_argument("--pack", required=True)

    p_pareto = sub.add_parser("pareto", help="Summarize Pareto frontier from Git Notes")
    p_pareto.add_argument("--worktree", required=True)
    p_pareto.add_argument("--export", choices=["json", "md"], default="json")

    p_distill = sub.add_parser("distill", help="Distill skills from trajectory.jsonl")
    p_distill.add_argument("--trace", required=True)
    p_distill.add_argument("--skills", required=True)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "eval":
            goal = _default_goal()
            pipeline = HardEvaluatorPipeline(
                gates=build_default_oss_gates(),
                compressor=LogCompressor(),
                pareto=ParetoRegistry(goal),
            )
            pdk = Sky130HdPdkPlugin().get_tech_spec()
            pack = ProjectPackSpec(
                pack_id="cli_eval",
                top_module="top",
                rtl_files=["rtl/top.sv"],
                hidden_test_entrypoint="verif/test_hidden.py",
                harness_md_path="harness.md",
            )
            diag = pipeline.evaluate(
                worktree_path=args.worktree,
                target_depth=EvalDepth(args.depth),
                pack=pack,
                pdk=pdk,
                resolved_cfg=ResolvedIR(data={}),
            )
            print(diag.model_dump_json())
            return 0

        if args.command == "audit":
            pipeline = HardEvaluatorPipeline(
                gates={},
                compressor=LogCompressor(),
                pareto=ParetoRegistry(_default_goal()),
            )
            pack = ProjectPackSpec(
                pack_id=args.pack,
                top_module="top",
                rtl_files=["rtl/top.sv"],
                hidden_test_entrypoint="verif/test_hidden.py",
                harness_md_path="harness.md",
            )
            rate = pipeline.run_preflight_mutation_audit(pack)
            print(json.dumps({"pack_id": args.pack, "mutation_capture_rate": rate}))
            return 0 if rate >= 0.95 else 1

        if args.command == "distill":
            recorder = TrajectoryRecorder(args.trace)
            registry = SkillRegistry(args.skills)
            distiller = OfflineSkillDistiller()
            steps = recorder.load_episode()
            pdk = Sky130HdPdkPlugin().get_tech_spec()
            pack = ProjectPackSpec(
                pack_id="distill",
                top_module="top",
                rtl_files=["rtl/top.sv"],
                hidden_test_entrypoint="verif/test_hidden.py",
                harness_md_path="harness.md",
            )
            new_skills = distiller.distill_from_episode(steps, pack, pdk)
            distiller.merge_into_registry(new_skills, registry)
            print(json.dumps({"distilled_count": len(new_skills)}))
            return 0

        if args.command == "run":
            pack_dir = Path(args.pack) if Path(args.pack).exists() else Path("packs") / args.pack
            pack = PackLoader().load(str(pack_dir))
            pdk = _get_pdk(args.pdk)
            goal = _load_goal(args.goal)
            pareto = ParetoRegistry(goal)
            orch = StateMachineOrchestrator(
                kernel=MiniSweKernel(
                    SandboxRunner(PathGuard(str(pack_dir), pack.writable_whitelist)),
                    PromptAssembler(),
                    work_dir=str(pack_dir),
                ),
                evaluator=HardEvaluatorPipeline(
                    gates=build_default_oss_gates(),
                    compressor=LogCompressor(),
                    pareto=pareto,
                ),
                worktree=WorktreeManager(str(pack_dir)),
                pareto=pareto,
                trajectory=TrajectoryRecorder(str(pack_dir / "rundir/trajectory.jsonl")),
                skill_registry=SkillRegistry(str(pack_dir / "rundir/skills.json")),
                distiller=OfflineSkillDistiller(),
                ledger=BudgetLedger(goal, trace_path=str(pack_dir / "rundir/trace.jsonl")),
                goal=goal,
            )
            frontier = orch.run(pack, pdk)
            print(json.dumps({"pack_id": pack.pack_id, "frontier_size": len(frontier)}))
            return 0

        if args.command == "pareto":
            entries = _read_git_notes_pareto(args.worktree)
            if args.export == "md":
                lines = ["| Commit | Status | Cost USD |", "| :--- | :--- | :--- |"]
                for e in entries:
                    status = e.get("diagnostic", {}).get("status_code", "UNKNOWN")
                    cost = e.get("cost_usd", 0.0)
                    lines.append(f"| {e['commit']} | {status} | {cost:.4f} |")
                print("\n".join(lines))
            else:
                print(json.dumps(entries, indent=2))
            return 0

        return 1
    except GoalHammerError as exc:
        print(json.dumps({"error": str(exc), "exit_code": exc.exit_code}), file=sys.stderr)
        return exc.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
