"""Hierarchical exceptions and deterministic exit codes for GoalHammer v2."""


class GoalHammerError(Exception):
    """Base class for all controlled GoalHammer exceptions."""

    exit_code: int = 1


class SecurityViolationError(GoalHammerError):
    """Path traversal, whitelist violation, shell=True, or disallowed tool."""

    exit_code: int = 10


class ConfigValidationError(GoalHammerError):
    """Protected key mutation, out-of-bounds parameter, or _meta resolution failure."""

    exit_code: int = 11


class ToolUnavailableError(GoalHammerError):
    """Target container or host is missing the required EDA tool."""

    exit_code: int = 12


class BudgetExhaustedError(GoalHammerError):
    """Wall-clock, max-turns, or USD budget limit reached."""

    exit_code: int = 13
