"""Invocation: turning a goal plus a project into an argv, and nothing else.

This module is the only place in GoalHammer that knows how `hammer-vlsi` is
called.  Everything it produces is plain data - a list of arguments and a
working directory - so that:

* the state machine can schedule an invocation without knowing the CLI,
* tests can assert the argv without running an EDA tool,
* a future "run it in a container" change touches one function.

Three facts about the CLI are load-bearing and are the reason this is not
inlined at the call site:

1. `-p` (project config) lands in `args["configs"]`, and may be repeated for
   multiple config files.  `-e` is the *environment* config and is NOT
   re-emitted into the output JSON - so a value that must appear in the release
   has to go through `-p`, not `-e`.
2. `--obj_dir` is where `*-output.json` lands, and it falls back to
   `HAMMER_DRIVER_OBJ_DIR`.  GoalHammer always passes it explicitly; an
   ambient env var silently redirecting the release is a debugging nightmare.
3. Per-activity run directories are separate flags (`--syn_rundir`,
   `--par_rundir`, ...).  Leaving them empty is fine (Hammer picks defaults),
   but the evaluator benefits from knowing them, so `rundir_flag()` exists.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from goalhammer.activity import ACTIVITIES, ActivityError, spec_for


#: Action names exposed by `action_map()` in `hammer/vlsi/cli_driver.py`.
#: GoalHammer's activity names happen to coincide with Hammer's action names
#: for all eight; the explicit map exists so that a future rename in Hammer is a
#: one-line change here rather than a silent mismatch.
ACTION_OF: Dict[str, str] = {a: a for a in ACTIVITIES}
ACTION_OF["sim"] = "sim"

#: Flags for per-activity run directories.
RUNDIR_FLAG: Dict[str, str] = {
    "synthesis": "--syn_rundir",
    "par": "--par_rundir",
    "drc": "--drc_rundir",
    "lvs": "--lvs_rundir",
    "sim": "--sim_rundir",
    "power": "--power_rundir",
    "formal": "--formal_rundir",
    "timing": "--timing_rundir",
}


class InvocationError(ValueError):
    """The invocation cannot be built from the given inputs."""


@dataclass(frozen=True)
class Invocation:
    """A fully resolved `hammer-vlsi` call.  Pure data, no behaviour on tools."""

    activity: str
    argv: Tuple[str, ...]
    cwd: str
    obj_dir: str
    #: Files the evaluator will look for afterwards, relative to `obj_dir`.
    expected_release: Tuple[str, ...]
    timeout_s: int = 3600

    def command(self) -> str:
        """A shell-safe rendering, for logs and for the agent's observation."""
        return " ".join(_quote(a) for a in self.argv)

    def as_dict(self) -> Dict[str, object]:
        return {
            "activity": self.activity,
            "argv": list(self.argv),
            "cwd": self.cwd,
            "obj_dir": self.obj_dir,
            "expected_release": list(self.expected_release),
            "timeout_s": self.timeout_s,
            "command": self.command(),
        }


def _quote(token: str) -> str:
    if token and all(c.isalnum() or c in "-_./=:" for c in token):
        return token
    return "'" + token.replace("'", "'\\''") + "'"


def effective_goal_path(goal_path: str) -> str:
    """The config that must reach Hammer through `-p`.

    Two-stage read is deliberate: Hammer merges `-p` files left to right, and
    the *later* file wins for scalars while `_meta: append` controls lists.
    Putting `vlsi.core.*` in the goal config means the goal decides which
    activity slots are filled, without any plugin knowing about goals.
    """
    return goal_path


def build_invocation(
    *,
    activity: str,
    project_configs: Sequence[str],
    obj_dir: str,
    cwd: str = ".",
    hammer_bin: str = "hammer-vlsi",
    to_step: Optional[str] = None,
    from_step: Optional[str] = None,
    output_json: Optional[str] = None,
    rundir: Optional[str] = None,
    top: Optional[str] = None,
    timeout_s: int = 3600,
) -> Invocation:
    """Build the argv for one activity.

    `project_configs` must already contain the file that carries `vlsi.core.*`
    and `technology.*`; this function does not synthesise config, it only
    arranges the command line.  Splitting it that way keeps `goal` and `state`
    out of the business of writing YAML.
    """
    try:
        spec = spec_for(activity)
    except ActivityError as exc:
        raise InvocationError(str(exc)) from exc

    if not project_configs:
        raise InvocationError("at least one project config (-p) is required")

    action = ACTION_OF[activity]
    argv: List[str] = [hammer_bin, action]

    for cfg in project_configs:
        argv.extend(["-p", cfg])

    argv.extend(["--obj_dir", obj_dir])

    if rundir:
        argv.extend([RUNDIR_FLAG[activity], rundir])
    if top:
        argv.extend(["-t", top])
    if from_step:
        # `--from_step` is an alias of `--start_before_step` (inclusive).
        argv.extend(["--from_step", from_step])
    if to_step:
        # `--to_step` is an alias of `--stop_after_step` (inclusive).
        argv.extend(["--to_step", to_step])

    # `-o` writes the *combined* result; the per-activity release is written by
    # the driver regardless.  Name it after the activity so two activities in
    # the same obj_dir cannot overwrite each other's combined output.
    argv.extend(["-o", output_json or "gh-%s-output.json" % activity])

    expected = ("%s-output.json" % activity,) if spec.required_release else ()
    return Invocation(
        activity=activity,
        argv=tuple(argv),
        cwd=cwd,
        obj_dir=obj_dir,
        expected_release=expected,
        timeout_s=timeout_s,
    )


def build_nop_invocation(
    *,
    activity: str,
    project_configs: Sequence[str],
    obj_dir: str,
    cwd: str = ".",
    timeout_s: int = 600,
) -> Invocation:
    """Same as `build_invocation`, with a short timeout.

    Nop plugins finish instantly; a nop run that takes more than a few minutes
    is stuck on something that is not the plugin (usually a missing PDK path
    that a tech hook is trying to resolve), and should fail loudly.
    """
    return build_invocation(
        activity=activity,
        project_configs=project_configs,
        obj_dir=obj_dir,
        cwd=cwd,
        timeout_s=timeout_s,
    )


def find_hammer() -> Optional[str]:
    """Locate `hammer-vlsi` without importing Hammer.

    Returns None when absent - `gh doctor` reports that rather than crashing.
    """
    import shutil

    return shutil.which("hammer-vlsi")


__all__ = [
    "ACTION_OF",
    "RUNDIR_FLAG",
    "Invocation",
    "InvocationError",
    "build_invocation",
    "build_nop_invocation",
    "effective_goal_path",
    "find_hammer",
]
