"""Validation for agent-generated patch.yml against whitelist and TechSpec bounds."""

from __future__ import annotations

from typing import Any, Dict, List
from pydantic import BaseModel, Field

from goalhammer.exceptions import ConfigValidationError
from goalhammer.schemas.pdk import TechSpec


class PatchConfig(BaseModel, frozen=True):
    """Validated incremental configuration patch."""

    values: Dict[str, Any] = Field(default_factory=dict)


class PatchValidator:
    """Ensure patch.yml only mutates allowed keys within TechSpec.tunable_bounds."""

    def validate_patch(
        self,
        patch_data: Dict[str, Any],
        allowed_keys: List[str],
        pdk: TechSpec,
    ) -> PatchConfig:
        if not isinstance(patch_data, dict):
            raise ConfigValidationError("patch.yml must be a mapping.")

        allowed_set = set(allowed_keys)
        for key, value in patch_data.items():
            if key not in allowed_set:
                raise ConfigValidationError(
                    f"Patch key '{key}' is not in allowed_keys {sorted(allowed_set)}."
                )
            if key in pdk.tunable_bounds:
                low, high = pdk.tunable_bounds[key]
                if not isinstance(value, (int, float)) or isinstance(value, bool):
                    raise ConfigValidationError(
                        f"Patch key '{key}' must be numeric, got {type(value).__name__}."
                    )
                if not (low <= float(value) <= high):
                    raise ConfigValidationError(
                        f"Patch key '{key}'={value} out of PDK bounds [{low}, {high}]."
                    )
        return PatchConfig(values=dict(patch_data))
