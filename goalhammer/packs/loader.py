"""Project Pack loader validating the five-tuple pack structure."""

from __future__ import annotations

from pathlib import Path
import yaml

from goalhammer.exceptions import ConfigValidationError
from goalhammer.schemas.pack import ProjectPackSpec


class PackLoader:
    """Load and validate pack.yaml + harness.md + RTL + hidden test entrypoint."""

    def load(self, pack_dir: str) -> ProjectPackSpec:
        root = Path(pack_dir).resolve()
        pack_yaml = root / "pack.yaml"
        if not pack_yaml.exists():
            raise ConfigValidationError(f"Missing pack.yaml in {pack_dir}")

        raw = yaml.safe_load(pack_yaml.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ConfigValidationError(f"Invalid pack.yaml in {pack_dir}")

        spec = ProjectPackSpec.model_validate(raw)
        harness_path = root / spec.harness_md_path
        if not harness_path.exists():
            raise ConfigValidationError(f"Missing harness.md at {harness_path}")
        if not spec.rtl_files:
            raise ConfigValidationError(f"Pack {spec.pack_id} has empty rtl_files")
        return spec
