"""Deterministic state machine: the shell around the agent.

**This module intentionally contains no transition table yet.**  The user is
supplying the table; until it arrives, inventing one here would mean writing
code against a guess and then rewriting it.  What *is* written down is the part
that does not depend on the table:

* the state record and what may be persisted (`State`),
* the rule that a transition is only legal if a gate says so (`Guard`),
* the rule that an unknown gate blocks exactly like a failure (`_blocking`).

When the table arrives it plugs into `TransitionTable` as data, not as code:
each row names a `from` state, an `on` event, a `to` state and an optional
`require` (a gate name that must be `pass`).  The machine then becomes a lookup
plus an assertion, which is small enough to read in one screen and hard enough
to bypass by accident.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from goalhammer.eval import PASS, Verdict

STATE_FILE = "gh-state.json"


class TransitionError(RuntimeError):
    """A transition was attempted that the table does not allow."""


@dataclass
class State:
    """Everything a resume needs.  No message history - that belongs to the agent."""

    #: Current layer.  Free-form on purpose: the vocabulary comes from the
    #: user's transition table, not from this module.
    layer: str = "IDLE"
    #: Which activities have completed their gates, in completion order.
    passed: List[str] = field(default_factory=list)
    #: Rounds and spend, for the budget check.
    rounds: int = 0
    activity_runs: int = 0
    started_at: float = field(default_factory=time.time)
    #: The last blocking verdict per activity, so a resume does not have to
    #: re-run an EDA job just to remember why it stopped.
    last_blocking: Dict[str, str] = field(default_factory=dict)
    #: Free-form counters the transition table may read (e.g. regress attempts).
    counters: Dict[str, int] = field(default_factory=dict)
    halted: str = ""

    def wall_seconds(self) -> float:
        return time.time() - self.started_at

    def bump(self, key: str, by: int = 1) -> int:
        self.counters[key] = self.counters.get(key, 0) + by
        return self.counters[key]

    def as_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["wall_seconds"] = int(self.wall_seconds())
        return d

    def save(self, run_dir: str | Path) -> Path:
        p = Path(run_dir) / STATE_FILE
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.as_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
        # Atomic replace: a killed run must never leave half a state file, or
        # resume reads a truncated one and starts from the wrong layer.
        tmp.replace(p)
        return p

    @classmethod
    def load(cls, run_dir: str | Path) -> "State":
        p = Path(run_dir) / STATE_FILE
        if not p.exists():
            return cls()
        raw = json.loads(p.read_text(encoding="utf-8"))
        raw.pop("wall_seconds", None)
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in raw.items() if k in known})


@dataclass(frozen=True)
class Transition:
    """One row of the user's table."""

    src: str
    event: str
    dst: str
    require: Tuple[str, ...] = ()
    note: str = ""


class TransitionTable:
    """A lookup over rows.  Missing rows are refusals, never defaults.

    A default row ("anything goes to anything") is the single most effective way
    to make a state machine decorative.  So `next()` raises when nothing matches.
    """

    def __init__(self, rows: Sequence[Transition]):
        self._rows: Dict[Tuple[str, str], Transition] = {}
        for r in rows:
            key = (r.src, r.event)
            if key in self._rows:
                raise TransitionError("duplicate transition %s --%s--> ..." % (r.src, r.event))
            self._rows[key] = r

    def __len__(self) -> int:
        return len(self._rows)

    def events_from(self, src: str) -> Tuple[str, ...]:
        return tuple(e for (s, e) in self._rows if s == src)

    def next(self, src: str, event: str) -> Transition:
        try:
            return self._rows[(src, event)]
        except KeyError:
            raise TransitionError(
                "no transition from %r on %r; legal events there: %s"
                % (src, event, ", ".join(self.events_from(src)) or "(none)")
            ) from None


class Guard:
    """Checks a transition's `require` gates before allowing it.

    Kept separate from `TransitionTable` so the table stays pure data that can
    be reviewed and versioned as YAML, and the checking logic can be tested
    without any table at all.
    """

    def __init__(self, verdicts: Mapping[str, Verdict]):
        self._verdicts = dict(verdicts)

    def check(self, require: Sequence[str]) -> Optional[str]:
        """Return the first unsatisfied requirement, or None."""
        for gate in require:
            v = self._verdicts.get(gate)
            if v is None:
                return "gate %r has no verdict (never run)" % gate
            if v.state != PASS:
                return "gate %r is %s: %s" % (gate, v.state, v.reason)
        return None


def fire(table: TransitionTable, state: State, event: str, guard: Optional[Guard] = None) -> Transition:
    """Apply one event.  Mutates `state` only after all checks pass."""
    t = table.next(state.layer, event)
    if guard is not None:
        problem = guard.check(t.require)
        if problem is not None:
            raise TransitionError(
                "refusing %s --%s--> %s: %s" % (t.src, t.event, t.dst, problem)
            )
    state.layer = t.dst
    return t


def load_table(path: str | Path) -> TransitionTable:
    """Read the table from YAML.

    Schema (one list entry per row):

        - from: IDLE
          on: plan
          to: L0
          require: []
    """
    import yaml

    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or []
    if not isinstance(raw, list):
        raise TransitionError("transition table must be a list of rows")
    rows = []
    for i, r in enumerate(raw):
        if not isinstance(r, Mapping):
            raise TransitionError("row %d must be a mapping" % i)
        missing = [k for k in ("from", "on", "to") if k not in r]
        if missing:
            raise TransitionError("row %d missing %s" % (i, ", ".join(missing)))
        req = r.get("require") or []
        if isinstance(req, str):
            req = [req]
        rows.append(
            Transition(
                src=str(r["from"]),
                event=str(r["on"]),
                dst=str(r["to"]),
                require=tuple(str(x) for x in req),
                note=str(r.get("note", "")),
            )
        )
    return TransitionTable(rows)


__all__ = [
    "STATE_FILE",
    "TransitionError",
    "State",
    "Transition",
    "TransitionTable",
    "Guard",
    "fire",
    "load_table",
]
