"""Strict write-whitelist path guard against traversal and symlink escapes."""

from __future__ import annotations

from pathlib import Path
from typing import List

from goalhammer.exceptions import SecurityViolationError


class PathGuard:
    """Enforce that writes stay within allowed relative prefixes of worktree_root."""

    def __init__(self, worktree_root: str, writable_whitelist: List[str]) -> None:
        self.worktree_root = Path(worktree_root).resolve()
        self.writable_whitelist = [self._normalize_prefix(p) for p in writable_whitelist]

    @staticmethod
    def _normalize_prefix(prefix: str) -> str:
        return prefix.strip().lstrip("/").rstrip("/")

    def assert_writable(self, target_path: str) -> str:
        """Resolve absolute path and reject symlinks/.. escapes or non-whitelisted paths."""
        raw_path = Path(target_path)
        candidate = raw_path if raw_path.is_absolute() else (self.worktree_root / raw_path)

        # Reject symlinks along any existing component inside worktree
        resolved = candidate.resolve()
        try:
            rel = resolved.relative_to(self.worktree_root)
        except ValueError as exc:
            raise SecurityViolationError(
                f"Path '{target_path}' escapes worktree root '{self.worktree_root}'."
            ) from exc

        rel_posix = rel.as_posix()
        for prefix in self.writable_whitelist:
            if rel_posix == prefix or rel_posix.startswith(prefix + "/"):
                return str(resolved)

        raise SecurityViolationError(
            f"Path '{rel_posix}' is outside writable_whitelist {self.writable_whitelist}."
        )
