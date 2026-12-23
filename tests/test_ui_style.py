"""RPL-18: kontras warna, ukuran sasaran sentuh, dan istilah di sumber layar (TC-32, INV-15)."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import classgate_common.enums as enums
import pytest
from classgate_common.screen_check import FORBIDDEN_WORDS, contrast
from classgate_hub.labels import ISTILAH, istilah

ROOT = Path(__file__).parents[1]
CSS = (ROOT / "hub/static/app.css").read_text(encoding="utf-8")
NODE_CSS = (ROOT / "node/classgate_node/fallback/templates/dasar.html").read_text(encoding="utf-8")
BACKGROUNDS = ("#ffffff", "#f5f7fb")  # kartu dan latar halaman


def test_text_colors_reach_contrast_on_both_backgrounds() -> None:
    colors = re.findall(r"--bs-btn-color: (#[0-9a-f]{6})", CSS)
    colors += [
        "#" + "".join(f"{int(part):02x}" for part in value.split(","))
        for value in re.findall(r"--bs-[a-z-]+-rgb: ([\d, ]+);", CSS)
    ]
    colors += re.findall(r"[{;]color:(#[0-9a-f]{6})", NODE_CSS)
    assert len(colors) >= 12
    low = [(c, b) for c in colors for b in BACKGROUNDS if contrast(c, b) < 4.5]
    assert low == []


def test_control_borders_reach_non_text_contrast() -> None:
    borders = re.findall(r"  border-color: (#[0-9a-f]{6})", CSS)
    assert borders and all(contrast(item, "#ffffff") >= 3 for item in borders)


@pytest.mark.parametrize(
    "selector", [".btn", ".navbar-brand", ".tautan", ".centang", ".form-control", ".form-select"]
)
def test_touch_targets_are_48_px(selector: str) -> None:
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", CSS)
    assert any(
        selector in [part.strip() for part in names.split(",")] and "min-height: 48px" in body
        for names, body in rules
    )


def test_templates_do_not_shrink_controls() -> None:
    for path in (ROOT / "hub/templates").glob("*.html"):
        small = re.findall(
            r"btn-sm|btn-group-sm|form-(?:select|control)-sm", path.read_text("utf-8")
        )
        assert not small, path.name


@pytest.mark.parametrize(
    "name",
    [
        "StatusHadir",
        "SumberStatus",
        "StatusSesi",
        "StatusKamera",
        "KodeAturanAig",
        "TingkatBukti",
        "StatusKasus",
        "StatusIzin",
        "KategoriIzin",
    ],
)
def test_every_code_shown_to_staff_has_a_term(name: str) -> None:
    assert [code for code in getattr(enums, name) if code.value not in ISTILAH] == []


def test_terms_follow_ssot() -> None:
    assert istilah(enums.StatusHadir.ALFA) == "Alfa"
    assert istilah(enums.StatusHadir.T1_KONFIRMASI) == "Perlu konfirmasi"
    assert istilah(enums.StatusHadir.BELUM_DIKETAHUI) == "Belum tercatat"


def test_no_judging_words_in_screens_or_messages() -> None:
    """INV-15 untuk templat, skrip, dan setiap teks di kode hub, node, dan pustaka bersama."""

    found = []
    for folder in ("hub/templates", "hub/static", "node/classgate_node/fallback/templates"):
        for path in (ROOT / folder).glob("*.*"):
            if path.suffix in {".html", ".js"}:
                found += [(path.name, w) for w in FORBIDDEN_WORDS.findall(path.read_text("utf-8"))]
    for folder in ("hub/classgate_hub", "node/classgate_node", "shared/classgate_common"):
        for path in (ROOT / folder).rglob("*.py"):
            if "tests" in path.parts or path.name == "screen_check.py":
                continue
            for item in ast.walk(ast.parse(path.read_text("utf-8"))):
                if isinstance(item, ast.Constant) and isinstance(item.value, str):
                    found += [(path.name, w) for w in FORBIDDEN_WORDS.findall(item.value)]
    assert found == []
