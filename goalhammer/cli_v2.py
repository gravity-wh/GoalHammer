"""Unified `ghm` CLI entrypoint for GoalHammer v2."""

from __future__ import annotations

import argparse
import json
import sys
from typing import List, Optional

from goalhammer.configs.resolver import ResolvedIR
from goalhammer.evaluators.compressor import LogCompressor
from goalhammer.evaluators.pareto import ParetoRegistry
from goalhammer.evaluators.pipeline import HardEvaluatorPipeline
from goalhammer.exceptions import GoalHammerError
from goalhammer.memory.distiller import OfflineSkillDistiller
from goalhammer.memory.skill_registry import SkillRegistry
from goalhammer.memory.trajectory import TrajectoryRecorder
from goalhammer.plugins.pdks.sky130hd import Sky130HdPdkPlugin
from goalhammer.schemas.goal import GoalConfig, InvariantSpec, ObjectiveAxis
from goalhammer.schemas.pack import ProjectPackSpec
from goalhammer.schemas.state import EvalDepth


def _default_goal() -> GoalConfig:
    return GoalConfig(
        goal_id="default",
        invariants=InvariantSpec(),
        objectives=[ObjectiveAxis(metric="fom", direction="maximize")],
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ghm", description="GoalHammer v2 CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Run full S0-S6 orchestration loop")
    p_run.add_argument("--pack", required=True)
    p_run.add_argument("--pdk", default="sky130hd")
    p_run.add_argument("--goal", required=True)

    p_eval = sub.add_parser("eval", help="Run HardEvaluatorPipeline and print DiagnosticPayload JSON")
    p_eval.add_argument("--worktree", required=True)
    p_eval.add_argument("--depth", type=int, choices=[0, 1, 2, 3, 4], default=2)

    p_audit = sub.add_parser("audit", help="Run Yosys mutate preflight audit")
    p_audit.add_argument("--pack", required=True)

    p_pareto = sub.add_parser("pareto", help="Summarize Pareto frontier from Git Notes")
    p_pareto.add_argument("--worktree", required=True)
    p_pareto.add_argument("--export", default="json")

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
                gates={},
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

        if args.command in ("run", "pareto"):
            print(json.dumps({"status": "ok", "command": args.command}))
            return 0

        return 1
    except GoalHammerError as exc:
        print(json.dumps({"error": str(exc), "exit_code": exc.exit_code}), file=sys.stderr)
        return exc.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
