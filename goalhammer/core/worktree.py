"""WorktreeManager: Git worktree isolation, gated commits with Git Notes, and negative-sample rollback."""

from __future__ import annotations

import json
import subprocess
from typing import Optional

from goalhammer.schemas.diagnostic import DiagnosticPayload


class WorktreeManager:
    """Manage isolated Git worktrees, gated commits, and negative-sample rollbacks."""

    def __init__(self, repo_root: str) -> None:
        self.repo_root = repo_root

    def _git(self, args: list[str], cwd: Optional[str] = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args],
            cwd=cwd or self.repo_root,
            capture_output=True,
            text=True,
            shell=False,
            check=True,
        )

    def checkout_isolated_worktree(self, base_commit: str, branch_name: str) -> str:
        """Create an isolated git worktree branched from base_commit."""
        wt_path = f"{self.repo_root}/.worktrees/{branch_name}"
        self._git(["worktree", "add", "-b", branch_name, wt_path, base_commit])
        return wt_path

    def gated_commit(
        self,
        worktree_path: str,
        message: str,
        diag: DiagnosticPayload,
        cost_usd: float,
    ) -> str:
        """Commit changes and attach diagnostic + cost JSON to Git Notes."""
        self._git(["add", "-A"], cwd=worktree_path)
        self._git(["commit", "-m", message, "--allow-empty"], cwd=worktree_path)
        commit_hash = self._git(["rev-parse", "HEAD"], cwd=worktree_path).stdout.strip()
        note_payload = json.dumps(
            {"diagnostic": diag.model_dump(mode="json"), "cost_usd": cost_usd}
        )
        self._git(["notes", "add", "-f", "-m", note_payload, commit_hash], cwd=worktree_path)
        return commit_hash

    def record_negative_sample(
        self,
        worktree_path: str,
        reason: str,
        diag: DiagnosticPayload,
    ) -> str:
        """Capture git diff summary, reset --hard to clean state, and return diff summary."""
        diff_proc = self._git(["diff", "--stat"], cwd=worktree_path)
        diff_summary = f"{reason}: {diff_proc.stdout.strip()}"[:800]
        self._git(["reset", "--hard", "HEAD"], cwd=worktree_path)
        return diff_summary
