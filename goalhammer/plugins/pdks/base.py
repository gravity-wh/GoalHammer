"""Base PDK plugin interface and unit normalization utilities."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Dict, List

from goalhammer.schemas.pdk import TechSpec


class BasePdkPlugin(ABC):
    """Abstract base class for technology PDK plugins."""

    @abstractmethod
    def get_tech_spec(self) -> TechSpec:
        """Return validated TechSpec for this PDK."""

    @abstractmethod
    def get_library_files(self, corner: str = "typical") -> Dict[str, List[str]]:
        """Return .lib / .lef / .gds file lists for the requested corner."""


class UnitNormalizer:
    """Normalize PDK-native timing, area, and power units."""

    @staticmethod
    def normalize_timing(value: float, pdk: TechSpec) -> float:
        """Convert PDK-native timing (e.g. ps in asap7, ns in sky130hd) to ns."""
        return value * pdk.time_unit_to_ns

    @staticmethod
    def normalize_area(value: float, pdk: TechSpec) -> float:
        return value * pdk.area_unit_to_um2

    @staticmethod
    def normalize_power(value: float, pdk: TechSpec) -> float:
        return value * pdk.power_unit_to_mw
