"""Validate every shipped YAML config against the real config loader.

This guards against config files drifting from the Pydantic models: with
``extra="forbid"`` on every config model, any bogus/renamed field makes
``load_config`` raise, so a stale example fails this test loudly instead of
being silently ignored at runtime.
"""

from pathlib import Path

import pytest

from meta_mcp.config.loader import load_config
from meta_mcp.config.models import MetaMCPConfig

# Repo root (tests/ -> repo root).
REPO_ROOT = Path(__file__).resolve().parent.parent

# Shipped YAML files that are NOT meta-mcp server configs and therefore must
# not be validated against ``MetaMCPConfig``.
NON_SERVER_CONFIGS = {
    # Apple "container" runtime spec for Qdrant (image/ports/volumes/...),
    # consumed by scripts/*apple-container*.sh, not by load_config.
    "apple-container-qdrant.yaml",
}


def _discover_shipped_configs() -> list[Path]:
    """Collect every shipped meta-mcp YAML config that must validate."""
    candidates: list[Path] = []
    candidates.extend(sorted((REPO_ROOT / "config").glob("*.yaml")))
    candidates.extend(sorted((REPO_ROOT / "examples").glob("*.yaml")))
    root_config = REPO_ROOT / "meta-server.yaml"
    if root_config.exists():
        candidates.append(root_config)
    return [p for p in candidates if p.name not in NON_SERVER_CONFIGS]


SHIPPED_CONFIGS = _discover_shipped_configs()


def test_shipped_configs_discovered() -> None:
    """Sanity check that discovery found the shipped configs (not an empty run)."""
    names = {p.name for p in SHIPPED_CONFIGS}
    assert "meta-server.yaml" in names
    assert "simple-config.yaml" in names
    assert "advanced-config.yaml" in names


@pytest.mark.parametrize(
    "config_path",
    SHIPPED_CONFIGS,
    ids=[str(p.relative_to(REPO_ROOT)) for p in SHIPPED_CONFIGS],
)
def test_shipped_config_validates(config_path: Path) -> None:
    """Every shipped YAML config loads and validates via the real loader."""
    config = load_config(str(config_path))
    assert isinstance(config, MetaMCPConfig)
