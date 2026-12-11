"""Goal: the one thing Hammer does not have.

Hammer is driven by a *configuration* - it answers "what is the design".
GoalHammer is driven by a *goal* - it answers "what would make this run worth
doing".  The distinction matters because only the goal knows about budgets,
targets and acceptable trade-offs, and only the goal is allowed to say a run
is finished.

A goal is deliberately plain data.  It has no methods that reach into tools,
because the moment a goal knows how to run something, it stops being a
specification and becomes a hidden controller.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

import yaml


class GoalError(ValueError):
    """The goal file is malformed or internally inconsistent."""


#: Comparison operators a predicate may use.  Kept to the six that map onto
#: real measurements; `in`/`not in` would let a predicate smuggle a set, and
#: a set is never a measurement.
_OPS = ("<=", ">=", "<", ">", "==", "!=")


def _freeze(v: Any) -> Any:
    """Make a scope value hashable so `Target` can stay frozen."""
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    if isinstance(v, (list, tuple)):
        return tuple(_freeze(x) for x in v)
    if isinstance(v, Mapping):
        return tuple(sorted((str(k), _freeze(x)) for k, x in v.items()))
    return str(v)


@dataclass(frozen=True)
class Target:
    """One numeric objective, e.g. `area_um2 <= 83000` on the `tt` corner."""

    metric: str
    op: str
    value: float
    #: `hard` blocks; `soft` only shapes the search.  The evaluator never
    #: averages a hard target into a score - that is how a run learns to trade
    #: correctness for PPA.
    kind: str = "hard"
    #: Optional scope, e.g. {"corner": "tt"}.  An unmet scope means "skip",
    #: not "fail", which is what lets one goal cover several corners.
    #: Stored as a tuple of pairs so the dataclass stays frozen (hashable);
    #: `scope_dict()` gives back a mapping when one is needed.
    scope: Tuple[Tuple[str, Any], ...] = ()
    note: str = ""

    def __post_init__(self) -> None:
        if self.op not in _OPS:
            raise GoalError("target %r: op must be one of %s" % (self.metric, _OPS))
        if self.kind not in ("hard", "soft"):
            raise GoalError("target %r: kind must be hard or soft" % self.metric)
        if isinstance(self.scope, Mapping):  # tolerate a dict at construction
            object.__setattr__(self, "scope", tuple(sorted((str(k), _freeze(v)) for k, v in self.scope.items())))

    def scope_dict(self) -> Dict[str, Any]:
        return dict(self.scope)

    def expr(self) -> str:
        return "%s %s %s" % (self.metric, self.op, self.value)

    def as_dict(self) -> Dict[str, Any]:
        return {
            "metric": self.metric,
            "op": self.op,
            "value": self.value,
            "kind": self.kind,
            "scope": dict(self.scope),
            "note": self.note,
        }


@dataclass(frozen=True)
class Budget:
    """The three limits that stop a run.  All optional; 0 means unlimited."""

    max_rounds: int = 0
    max_wall_seconds: int = 0
    max_activity_runs: int = 0

    def exhausted(self, rounds: int = 0, wall: float = 0.0, activity_runs: int = 0) -> Optional[str]:
        if self.max_rounds and rounds >= self.max_rounds:
            return "max_rounds (%d)" % self.max_rounds
        if self.max_wall_seconds and wall >= self.max_wall_seconds:
            return "max_wall_seconds (%d)" % self.max_wall_seconds
        if self.max_activity_runs and activity_runs >= self.max_activity_runs:
            return "max_activity_runs (%d)" % self.max_activity_runs
        return None


@dataclass(frozen=True)
class Goal:
    """A run's specification.

    `activities` is the subset of Hammer's eight that this goal requires.  It is
    a subset, never a superset: GoalHammer cannot invent an activity, it can
    only choose which of Hammer's to demand and in what order.
    """

    name: str
    design: str
    technology: str
    #: Ordered; the state machine will follow this order when no other
    #: transition applies.  Must be a subset of goalhammer.activity.ACTIVITIES.
    activities: Tuple[str, ...]
    targets: Tuple[Target, ...] = ()
    budget: Budget = field(default_factory=Budget)
    #: Free-form context, injected verbatim into the agent's system prompt.
    #: Keep it short: this text is re-sent every turn.
    notes: str = ""
    #: Where the design's sources live, relative to the run root.
    design_root: str = "."

    def __post_init__(self) -> None:
        from goalhammer.activity import ACTIVITIES

        bad = [a for a in self.activities if a not in ACTIVITIES]
        if bad:
            raise GoalError(
                "goal %r asks for unknown activities %s; allowed: %s"
                % (self.name, bad, ", ".join(ACTIVITIES))
            )
        if not self.activities:
            raise GoalError("goal %r lists no activities" % self.name)

    @property
    def hard_targets(self) -> Tuple[Target, ...]:
        return tuple(t for t in self.targets if t.kind == "hard")

    @property
    def soft_targets(self) -> Tuple[Target, ...]:
        return tuple(t for t in self.targets if t.kind == "soft")

    def as_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "design": self.design,
            "technology": self.technology,
            "design_root": self.design_root,
            "activities": list(self.activities),
            "targets": [t.as_dict() for t in self.targets],
            "budget": {
                "max_rounds": self.budget.max_rounds,
                "max_wall_seconds": self.budget.max_wall_seconds,
                "max_activity_runs": self.budget.max_activity_runs,
            },
            "notes": self.notes,
        }


def _target(raw: Mapping[str, Any], idx: int) -> Target:
    if not isinstance(raw, Mapping):
        raise GoalError("target[%d] must be a mapping" % idx)
    missing = [k for k in ("metric", "op", "value") if k not in raw]
    if missing:
        raise GoalError("target[%d] missing %s" % (idx, ", ".join(missing)))
    return Target(
        metric=str(raw["metric"]),
        op=str(raw["op"]),
        value=float(raw["value"]),
        kind=str(raw.get("kind", "hard")),
        scope=dict(raw.get("scope") or {}),
        note=str(raw.get("note", "")),
    )


def load_goal(path: str | Path) -> Goal:
    """Read a `goal.yaml`.  Unknown top-level keys are rejected.

    Rejecting unknown keys is the whole point: a typo in `activites:` would
    otherwise silently produce a goal with zero activities and a run that
    never gates anything.
    """
    p = Path(path)
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    if not isinstance(raw, Mapping):
        raise GoalError("%s: top level must be a mapping" % p)

    allowed = {"name", "design", "technology", "design_root", "activities", "targets", "budget", "notes"}
    unknown = set(raw) - allowed
    if unknown:
        raise GoalError("%s: unknown key(s) %s" % (p, ", ".join(sorted(unknown))))

    for required in ("name", "design", "technology", "activities"):
        if required not in raw:
            raise GoalError("%s: missing required key %r" % (p, required))

    activities = raw["activities"]
    if not isinstance(activities, list):
        raise GoalError("%s: activities must be a list" % p)

    b = raw.get("budget") or {}
    budget = Budget(
        max_rounds=int(b.get("max_rounds", 0) or 0),
        max_wall_seconds=int(b.get("max_wall_seconds", 0) or 0),
        max_activity_runs=int(b.get("max_activity_runs", 0) or 0),
    )

    targets = tuple(_target(t, i) for i, t in enumerate(raw.get("targets") or []))

    return Goal(
        name=str(raw["name"]),
        design=str(raw["design"]),
        technology=str(raw["technology"]),
        activities=tuple(str(a) for a in activities),
        targets=targets,
        budget=budget,
        notes=str(raw.get("notes", "")),
        design_root=str(raw.get("design_root", ".")),
    )


__all__ = ["Goal", "Target", "Budget", "GoalError", "load_goal"]
