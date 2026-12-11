"""Project Pack contract."""

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class ProjectPackSpec(BaseModel, frozen=True):
    pack_id: str
    top_module: str
    rtl_files: List[str]
    writable_whitelist: List[str] = Field(
        default_factory=lambda: ["rtl/", "verif/", "docs/", "rundir/agent_tb/"]
    )
    hidden_test_entrypoint: str
    formal_config_path: Optional[str] = None
    vlsi_inputs: Dict[str, Any] = Field(default_factory=dict)
    harness_md_path: str
    submodules: List[str] = Field(default_factory=list)
