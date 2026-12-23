"""Uji asap paket node."""

import importlib

import pytest
from classgate_node.main import EXIT_CONFIG, main

MODULES = [
    "classgate_node",
    "classgate_node.cli",
    "classgate_node.enroll",
    "classgate_node.fakes",
    "classgate_node.fallback",
    "classgate_node.fallback.app",
    "classgate_node.fallback.certificate",
    "classgate_node.fallback.service",
    "classgate_node.health",
    "classgate_node.health.monitor",
    "classgate_node.identity",
    "classgate_node.indicator",
    "classgate_node.indicator.driver",
    "classgate_node.interfaces",
    "classgate_node.main",
    "classgate_node.pqt",
    "classgate_node.pqt.commands",
    "classgate_node.pqt.metrics",
    "classgate_node.pqt.profile",
    "classgate_node.pqt.sc02",
    "classgate_node.pqt.types",
    "classgate_node.store",
    "classgate_node.store.database",
    "classgate_node.store.events",
    "classgate_node.store.templates",
    "classgate_node.sync",
    "classgate_node.sync.client",
    "classgate_node.sync.config",
    "classgate_node.sync.runtime",
    "classgate_node.sync.service",
    "classgate_node.sync.transport",
    "classgate_node.vision",
    "classgate_node.vision.decide",
    "classgate_node.vision.detector",
    "classgate_node.vision.motion",
    "classgate_node.vision.pad",
    "classgate_node.vision.pipeline",
    "classgate_node.vision.quality",
    "classgate_node.vision.recognize",
    "classgate_node.runner",
    "classgate_node.vision.models",
    "classgate_node.vision.source",
    "classgate_node.vision.tracker",
]


@pytest.mark.parametrize("module", MODULES)
def test_import(module: str) -> None:
    """Setiap modul node dapat diimpor."""
    assert importlib.import_module(module)


def test_main_reports_missing_configuration(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Konfigurasi kosong memberi kode 78 supaya systemd tidak mengulang terus."""
    for key in ("HUB_URL", "CAMERA_RTSP_URL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr("classgate_node.main.signal.signal", lambda *_: None)
    assert main() == EXIT_CONFIG
    assert "HUB_URL, CAMERA_RTSP_URL" in capsys.readouterr().err
