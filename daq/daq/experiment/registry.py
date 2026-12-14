"""Module registry for hardware plugins (HV, digitizers, VME modules).

Each hardware type implements ModulePlugin with:
- config_schema: Pydantic model for validation
- resource_keys(cfg): deterministic lock identifiers
- output_branches(cfg): uproot branch specs per event
- create_driver(cfg, sim): instantiates real or simulated hardware
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel


class ModulePlugin(ABC):
    """Base class for hardware module plugins."""

    @abstractmethod
    def config_schema(self) -> type[BaseModel]:
        """Pydantic model for this module's configuration."""
        ...

    @abstractmethod
    def resource_keys(self, cfg: dict) -> set[tuple]:
        """Deterministic lock identifiers for resource arbitration."""
        ...

    @abstractmethod
    def output_branches(self, cfg: dict) -> dict[str, Any]:
        """Uproot branch specifications per event (name -> type spec)."""
        ...

    @abstractmethod
    def create_driver(self, cfg: dict, sim: bool = False):
        """Instantiate real or simulated hardware driver."""
        ...


@dataclass
class BranchSpec:
    """Specification for an uproot output branch."""
    dtype: str  # numpy dtype or awkward type string
    shape: tuple[int, ...] | None = None  # None for variable-length


class ModuleRegistry:
    """Registry of hardware module plugins."""

    def __init__(self):
        self._plugins: dict[str, ModulePlugin] = {}

    def register(self, plugin_id: str, plugin: ModulePlugin) -> None:
        """Register a hardware module plugin."""
        if plugin_id in self._plugins:
            raise ValueError(f"Plugin {plugin_id!r} already registered")
        self._plugins[plugin_id] = plugin

    def get(self, plugin_id: str) -> ModulePlugin:
        """Get a registered plugin by ID."""
        if plugin_id not in self._plugins:
            raise KeyError(f"Plugin {plugin_id!r} not found")
        return self._plugins[plugin_id]

    def list(self) -> list[str]:
        """List all registered plugin IDs."""
        return list(self._plugins.keys())


# Global registry instance
_registry = ModuleRegistry()


def get_registry() -> ModuleRegistry:
    """Get the global module registry."""
    return _registry


def register_plugin(plugin_id: str, plugin: ModulePlugin) -> None:
    """Register a plugin in the global registry."""
    _registry.register(plugin_id, plugin)
