"""Uji asap paket hub."""

import importlib

import pytest

MODULES = [
    "classgate_hub",
    "classgate_hub.admin",
    "classgate_hub.aig",
    "classgate_hub.api",
    "classgate_hub.auth",
    "classgate_hub.deriver",
    "classgate_hub.dispatcher",
    "classgate_hub.ess",
    "classgate_hub.ingest",
    "classgate_hub.leave",
    "classgate_hub.migrations",
    "classgate_hub.models",
    "classgate_hub.pnc",
    "classgate_hub.portal",
    "classgate_hub.reports",
    "classgate_hub.scheduler",
    "classgate_hub.verification",
]


@pytest.mark.parametrize("module", MODULES)
def test_import(module: str) -> None:
    """Setiap modul hub dapat diimpor."""
    assert importlib.import_module(module)
