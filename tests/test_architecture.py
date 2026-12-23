"""Enforce the inward-only dependency rule and the matching test stack."""

from __future__ import annotations

import ast
from importlib.metadata import version
from pathlib import Path

import homeassistant
import pytest

PACKAGE = (
    Path(__file__).parents[1] / "custom_components" / "ha_hisource_managed_switches"
)
PRESENTATION = {
    "config_flow",
    "entity",
    "sensor",
    "switch",
    "binary_sensor",
    "button",
    "event",
}
# Layer directory -> module prefixes that layer must never import.
FORBIDDEN = {
    "domain": {"homeassistant", "cryptography", "aiohttp"},
    "infrastructure": {"homeassistant.components"},
    "application": {"homeassistant.components"},
}
FORBIDDEN_SIBLINGS = {
    "domain": {"application", "infrastructure", "coordinator", *PRESENTATION},
    "infrastructure": {"application", "coordinator", *PRESENTATION},
    "application": {*PRESENTATION},
}


def _imports(path: Path, layer: str) -> set[str]:
    """Return absolute module names and first-level sibling names imported."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                names.add(node.module)
            elif node.level == 1 and layer != "root":
                names.add(node.module or "")  # same-layer sibling
            elif node.level == 2 and node.module:
                names.add(node.module.split(".")[0])
    return names


@pytest.mark.parametrize("layer", sorted(FORBIDDEN))
def test_layer_imports_point_inward(layer: str) -> None:
    """No layer imports a module that sits above it."""
    files = sorted(
        p for p in (PACKAGE / layer).glob("*.py") if not p.name.startswith(".")
    )
    assert files
    for path in files:
        for name in _imports(path, layer):
            assert not any(
                name == bad or name.startswith(f"{bad}.") for bad in FORBIDDEN[layer]
            ), f"{path.name} imports {name}"
            assert name not in FORBIDDEN_SIBLINGS[layer], f"{path.name} imports {name}"


def test_adapter_implements_the_switch_port() -> None:
    """The port lists exactly the operations the adapter implements."""
    from typing import get_protocol_members

    from custom_components.ha_hisource_managed_switches.domain.ports import SwitchPort
    from custom_components.ha_hisource_managed_switches.infrastructure.adapter import (
        HiSourceAdapter,
    )

    members = get_protocol_members(SwitchPort)
    assert members == {
        "async_get_identity",
        "async_fetch",
        "async_set_ports_enabled",
        "async_set_loop_prevention",
        "async_set_jumbo_frame",
        "async_set_eee",
        "async_clear_counters",
        "async_reboot",
        "async_close",
    }
    assert all(callable(getattr(HiSourceAdapter, name)) for name in members)


def test_test_stack_matches_home_assistant() -> None:
    """The plugin and habluetooth are the versions this Home Assistant uses."""
    constraints = Path(homeassistant.__file__).parent / "package_constraints.txt"
    lines = constraints.read_text(encoding="utf-8").splitlines()
    assert version("pytest-homeassistant") == version("homeassistant")
    assert f"habluetooth=={version('habluetooth')}" in lines
