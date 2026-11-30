"""Deterministic smoke tests for base package structure and metadata."""

import importlib
from importlib.metadata import version
from types import ModuleType

import pytest

import dian_lakehouse


def test_root_package_exposes_non_empty_version() -> None:
    """Verify root package exports a valid non-empty version string."""
    assert isinstance(dian_lakehouse.__version__, str)
    assert dian_lakehouse.__version__.strip()


def test_package_version_matches_installed_metadata() -> None:
    """Verify __version__ stays synchronized with installed package metadata."""
    assert dian_lakehouse.__version__ == version("dian-ubl-lakehouse")


@pytest.mark.parametrize(
    "subpackage",
    [
        "dian_lakehouse.generator",
        "dian_lakehouse.ingestion",
        "dian_lakehouse.orchestration",
    ],
)
def test_subpackages_are_importable(subpackage: str) -> None:
    """Verify all architectural subpackages import cleanly without side effects."""
    module = importlib.import_module(subpackage)
    assert isinstance(module, ModuleType)
    assert module.__doc__ is not None
    assert module.__doc__.strip()
