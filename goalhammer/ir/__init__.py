"""Reading Hammer's release files without importing Hammer.

Hammer writes `<activity>-output.json` and `<activity>-output-full.json` into
`obj_dir` after each activity.  These are the *only* structured thing a run
leaves behind, and they are already in Hammer IR shape, so GoalHammer reads
them as plain JSON instead of re-parsing Tcl or grepping logs.

Keeping this module free of `import hammer` has two payoffs:

* the skeleton runs on a machine with no Hammer installed (`gh plan --nop`),
* the evaluator can be unit-tested against fixture JSON that was captured once
  from a real run, without an EDA host in the loop.

When Hammer *is* installed, `to_hammer_ir()` hands the same dict to Hammer's own
`HammerDatabase`, so there is still exactly one IR implementation.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterator, Mapping, Optional, Tuple

from goalhammer.activity import ACTIVITIES, output_file, output_full_file


class ReleaseError(RuntimeError):
    """A release file exists but cannot be trusted."""


def release_path(obj_dir: str | Path, activity: str) -> Path:
    return Path(obj_dir) / output_file(activity)


def full_release_path(obj_dir: str | Path, activity: str) -> Path:
    return Path(obj_dir) / output_full_file(activity)


def load_release(obj_dir: str | Path, activity: str, *, full: bool = False) -> Optional[Dict[str, Any]]:
    """Return the parsed release, or None when the file is absent.

    Absent is *not* an error: it means the activity has not run yet.  A file
    that exists but is not a JSON object *is* an error - that is the case where
    a truncated write is being mistaken for a result, which is exactly the
    failure mode `remote.py`'s rc-file rule was invented for.
    """
    p = full_release_path(obj_dir, activity) if full else release_path(obj_dir, activity)
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ReleaseError("%s: not valid JSON (%s)" % (p, exc)) from exc
    if not isinstance(data, dict):
        raise ReleaseError("%s: expected a JSON object, got %s" % (p, type(data).__name__))
    return data


def dig(data: Mapping[str, Any], dotted: str, default: Any = None) -> Any:
    """Read a Hammer IR key by its dotted name, e.g. `synthesis.outputs.output_files`.

    Hammer's IR uses dots *inside* keys as well as between them
    (`vlsi.builtins.is_complete` is one key holding a dict, not three nested
    dicts), so a plain `split(".")` walk is wrong.  The rule that matches
    Hammer's own `set_setting` is: at each step, try the longest remaining
    dotted prefix first, then fall back to ever shorter prefixes.
    """
    parts = dotted.split(".")
    cur: Any = data
    i = 0
    while i < len(parts):
        if not isinstance(cur, Mapping):
            return default
        # longest prefix first
        for j in range(len(parts), i, -1):
            key = ".".join(parts[i:j])
            if key in cur:
                cur = cur[key]
                i = j
                break
        else:
            return default
    return cur


def has_key(data: Mapping[str, Any], dotted: str) -> bool:
    sentinel = object()
    return dig(data, dotted, sentinel) is not sentinel


def iter_missing(data: Mapping[str, Any], keys: Iterator[str] | Tuple[str, ...]) -> Iterator[str]:
    for k in keys:
        if not has_key(data, k):
            yield k


def present_activities(obj_dir: str | Path) -> Tuple[str, ...]:
    return tuple(a for a in ACTIVITIES if release_path(obj_dir, a).exists())


def to_hammer_ir(data: Mapping[str, Any]) -> Any:
    """Hand the dict to Hammer's own database, when Hammer is importable.

    Deliberately lazy: `import hammer` pulls in pydantic models and a fairly
    large import graph, which the skeleton does not need.
    """
    try:
        from hammer.config import HammerDatabase  # type: ignore
    except Exception as exc:  # pragma: no cover - only when hammer is absent
        raise ReleaseError(
            "hammer-vlsi is not installed; install with `pip install -e .[hammer]`"
        ) from exc
    return HammerDatabase(dict(data))


__all__ = [
    "ReleaseError",
    "release_path",
    "full_release_path",
    "load_release",
    "dig",
    "has_key",
    "iter_missing",
    "present_activities",
    "to_hammer_ir",
]
