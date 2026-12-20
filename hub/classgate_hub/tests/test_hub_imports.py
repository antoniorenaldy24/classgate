"""Uji asap paket hub."""

import importlib

import pytest

MODULES = [
    "classgate_hub",
    "classgate_hub.admin",
    "classgate_hub.aig",
    "classgate_hub.aig.service",
    "classgate_hub.api",
    "classgate_hub.api.admin",
    "classgate_hub.api.aig",
    "classgate_hub.api.auth",
    "classgate_hub.api.health",
    "classgate_hub.api.leave",
    "classgate_hub.api.portal",
    "classgate_hub.api.sesi",
    "classgate_hub.api.verification",
    "classgate_hub.api.web",
    "classgate_hub.app",
    "classgate_hub.auth",
    "classgate_hub.auth.dependencies",
    "classgate_hub.auth.passwords",
    "classgate_hub.auth.rbac",
    "classgate_hub.auth.service",
    "classgate_hub.db",
    "classgate_hub.deriver",
    "classgate_hub.deriver.models",
    "classgate_hub.deriver.rules",
    "classgate_hub.deriver.service",
    "classgate_hub.deriver",
    "classgate_hub.dispatcher",
    "classgate_hub.ess",
    "classgate_hub.ess.models",
    "classgate_hub.ess.rules",
    "classgate_hub.ess.service",
    "classgate_hub.errors",
    "classgate_hub.export_openapi",
    "classgate_hub.ingest",
    "classgate_hub.leave",
    "classgate_hub.leave.models",
    "classgate_hub.leave.service",
    "classgate_hub.logging_config",
    "classgate_hub.migrations",
    "classgate_hub.models",
    "classgate_hub.pnc",
    "classgate_hub.pnc.service",
    "classgate_hub.portal",
    "classgate_hub.portal.service",
    "classgate_hub.repositories",
    "classgate_hub.reports",
    "classgate_hub.scheduler",
    "classgate_hub.scheduler.background",
    "classgate_hub.scheduler.service",
    "classgate_hub.seed",
    "classgate_hub.services",
    "classgate_hub.services.health",
    "classgate_hub.services.importer",
    "classgate_hub.services.audit",
    "classgate_hub.settings",
    "classgate_hub.verification",
    "classgate_hub.verification.local",
    "classgate_hub.verification.models",
    "classgate_hub.verification.service",
]


@pytest.mark.parametrize("module", MODULES)
def test_import(module: str) -> None:
    """Setiap modul hub dapat diimpor."""
    assert importlib.import_module(module)
