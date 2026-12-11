"""Project: the run directory, and the Hammer config it implies.

Why a project layer at all?  Because Hammer's notion of "a run" is a set of
`-p` config files plus an `--obj_dir`, and neither the goal nor the state
machine should be assembling that.  This module owns exactly that translation
and nothing else.

The generated config is deliberately *minimal and explicit*.  It sets the
`vlsi.core.*` selectors to the nop plugins by default so that a fresh checkout
can run `gh plan --nop` and see a release file appear without any EDA tool,
which is the fastest way to catch packaging and path mistakes.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

import yaml

from goalhammer.activity import ACTIVITIES, ActivityError, NOP_PLUGIN, SELECTOR_KEY, spec_for
from goalhammer.goal import Goal


RUN_DIRS = ("obj", "runs", "logs")


class ProjectError(ValueError):
    pass


@dataclass
class Project:
    """A run root: where the config, the objects and the logs live."""

    root: Path
    goal: Goal
    #: `activity -> python module path` for each `vlsi.core.<x>_tool`.
    plugins: Dict[str, str] = field(default_factory=dict)
    #: `technology` module path for `vlsi.core.technology`.
    technology: str = ""
    #: Extra config files appended to `-p`, after the generated one.
    extra_configs: List[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.root = Path(self.root).resolve()
        if self.plugins:
            bad = [a for a in self.plugins if a not in ACTIVITIES]
            if bad:
                raise ProjectError(
                    "unknown activity/activities %s; allowed: %s" % (bad, ", ".join(ACTIVITIES))
                )

    # -- paths ---------------------------------------------------------
    @property
    def obj_dir(self) -> Path:
        return self.root / "obj"

    @property
    def config_path(self) -> Path:
        return self.root / "gh-config.yml"

    def design_root(self) -> Path:
        return (self.root / self.goal.design_root).resolve()

    # -- config --------------------------------------------------------
    def hammer_config(self) -> Dict[str, Any]:
        """The dict that becomes `gh-config.yml`.

        Only two namespaces are written: `vlsi.core` (which plugins) and
        `technology.core` (which stackup/site the tech plugin must supply).
        Everything else - design files, clocks, corners - is left to the
        project's own config, because duplicating it here would create a second
        place for the same fact and the two would drift.
        """
        plugins = dict(self.plugins)
        # Default to Hammer's own no-ops so that an unconfigured project is
        # still *runnable*.  An activity the goal did not ask for is left alone.
        for a in self.goal.activities:
            plugins.setdefault(a, NOP_PLUGIN[a])

        core: Dict[str, Any] = {
            # Hammer's own default; overridden below when a technology is given.
            "technology": self.technology or "hammer.technology.nop",
            "node": 0,
            "build_system": "none",
        }
        for a, mod in plugins.items():
            key = SELECTOR_KEY[a].split(".")[-1]
            core[key] = mod

        cfg: Dict[str, Any] = {
            # `is_complete` must be true for a config that drives a whole run;
            # Hammer refuses to treat a partial output as a project config.
            "vlsi.builtins": {"is_complete": True},
            "vlsi.core": core,
        }
        if self.technology:
            cfg["technology.core"] = {"stackup": None, "special_cells": None}
        return cfg

    def write_config(self) -> Path:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(
            yaml.safe_dump(self.hammer_config(), sort_keys=False, allow_unicode=True),
            encoding="utf-8",
        )
        return self.config_path

    def project_configs(self) -> List[str]:
        """`-p` list passed to every invocation, in order."""
        paths = [str(self.config_path)]
        paths.extend(str(Path(p).resolve()) for p in self.extra_configs)
        return paths

    def ensure_dirs(self) -> None:
        for d in RUN_DIRS:
            (self.root / d).mkdir(parents=True, exist_ok=True)


def new_project(root: str | Path, goal: Goal, **kw: Any) -> Project:
    p = Project(root=Path(root), goal=goal, **kw)
    p.ensure_dirs()
    p.write_config()
    return p


def check_activity(name: str) -> None:
    try:
        spec_for(name)
    except ActivityError as exc:
        raise ProjectError(str(exc)) from exc


__all__ = ["Project", "ProjectError", "new_project", "check_activity", "RUN_DIRS"]
