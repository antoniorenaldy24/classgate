"""Uji asap paket shared."""

import importlib

import pytest

MODULES = [
    "classgate_common",
    "classgate_common.crypto",
    "classgate_common.enums",
    "classgate_common.events",
    "classgate_common.hashing",
    "classgate_common.signing",
    "classgate_common.timeutil",
    "classgate_common.verification_rules",
]


@pytest.mark.parametrize("module", MODULES)
def test_import(module: str) -> None:
    """Setiap modul shared dapat diimpor."""
    assert importlib.import_module(module)
