"""Shared deterministic and offline pytest fixtures for dian-ubl-lakehouse."""

import io
import logging
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path

import pytest

from dian_lakehouse.generator import GenerationSummary, generate_synthetic_batch
from dian_lakehouse.logging_config import configure_logging

LoggerSetupFn = Callable[[str, Sequence[str]], tuple[logging.Logger, io.StringIO]]

_ENV_KEYS_TO_CLEAR: tuple[str, ...] = (
    "SOCRATA_APP_TOKEN",
    "DUCKDB_PATH",
    "RAW_XML_DIR",
    "TRM_API_URL",
    "SYNTHETIC_SEED",
    "LOG_LEVEL",
)


@pytest.fixture(scope="session")
def repo_root() -> Path:
    """Return absolute path to repository root for read-only sample inspections."""
    return Path(__file__).resolve().parents[1]


@pytest.fixture(scope="session")
def sample_xml_dir(repo_root: Path) -> Path:
    """Return path to versioned synthetic XML samples under data/sample/."""
    path = repo_root / "data" / "sample"
    assert path.is_dir()
    return path


@pytest.fixture(scope="session")
def sample_cop_invoice_bytes(sample_xml_dir: Path) -> bytes:
    """Read reference COP standard invoice XML bytes."""
    return (sample_xml_dir / "invoice_cop_standard.xml").read_bytes()


@pytest.fixture(scope="session")
def sample_usd_holiday_bytes(sample_xml_dir: Path) -> bytes:
    """Read reference USD Colombian holiday invoice XML bytes."""
    return (sample_xml_dir / "invoice_usd_holiday.xml").read_bytes()


@pytest.fixture(scope="session")
def sample_credit_note_bytes(sample_xml_dir: Path) -> bytes:
    """Read reference partial COP credit note XML bytes."""
    return (sample_xml_dir / "credit_note_partial.xml").read_bytes()


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate working directory and clear runtime env vars so local .env is ignored."""
    monkeypatch.chdir(tmp_path)
    for env_key in _ENV_KEYS_TO_CLEAR:
        monkeypatch.delenv(env_key, raising=False)
    return tmp_path


@pytest.fixture
def isolated_package_logger() -> Iterator[LoggerSetupFn]:
    """Provide isolated dian_lakehouse logger bound to an in-memory stderr stream."""
    pkg_logger = logging.getLogger("dian_lakehouse")
    root_logger = logging.getLogger()

    orig_level = pkg_logger.level
    orig_propagate = pkg_logger.propagate
    orig_pkg_handlers = list(pkg_logger.handlers)
    orig_pkg_filters = list(pkg_logger.filters)
    orig_root_filters = {id(h): (h, list(h.filters)) for h in root_logger.handlers}

    def _setup(
        level: str = "INFO", secrets: Sequence[str] = ()
    ) -> tuple[logging.Logger, io.StringIO]:
        configured = configure_logging(level=level, secrets_to_redact=secrets)
        stream_buffer = io.StringIO()
        for handler in configured.handlers:
            if getattr(handler, "_dian_lakehouse_managed", False) and isinstance(
                handler, logging.StreamHandler
            ):
                handler.setStream(stream_buffer)
        return configured, stream_buffer

    try:
        yield _setup
    finally:
        pkg_logger.handlers = orig_pkg_handlers
        pkg_logger.filters = orig_pkg_filters
        pkg_logger.setLevel(orig_level)
        pkg_logger.propagate = orig_propagate
        for handler, saved_filters in orig_root_filters.values():
            handler.filters = saved_filters


@pytest.fixture
def deterministic_batch(tmp_path: Path) -> tuple[GenerationSummary, Path]:
    """Generate a compact synthetic UBL 2.1 batch including malformed quarantine files."""
    batch_dir = tmp_path / "ubl_batch"
    summary = generate_synthetic_batch(
        batch_dir,
        count=16,
        seed=2025,
        include_malformed=True,
    )
    return summary, batch_dir
