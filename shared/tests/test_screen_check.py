"""Uji alat pemeriksa layar: temuan harus muncul, halaman yang baik harus lolos."""

from __future__ import annotations

import pytest
from classgate_common.screen_check import contrast, problems

GOOD = """<!doctype html><html lang="id"><head><title>Uji</title></head><body>
<h1>Kehadiran</h1><h2>Kelas</h2><label for="a">Nama</label><input id="a">
<label><input type="checkbox"> Setuju</label><input type="hidden" name="x">
<button aria-label="Tambah">+</button><script>const x = "ALFA";</script>{}</body></html>"""


def test_good_page_has_no_findings() -> None:
    assert problems(GOOD.format(""), codes={"ALFA"}) == []


@pytest.mark.parametrize(
    ("html", "finding"),
    [
        ('<input id="b">', "input tanpa nama: b"),
        ('<select name="c"></select>', "select tanpa nama: c"),
        ('<button id="d"> </button>', "button tanpa nama: d"),
        ('<p id="a"></p>', "id ganda: a"),
        ("<h4>Jauh</h4>", "judul melompat dari h2 ke h4"),
        ("<h1>Lagi</h1>", "h1 berjumlah 2"),
        ("<table><tr><th>Nama</th></tr></table>", "th tanpa scope: Nama"),
        ('<img src="x.png">', "img tanpa alt: x.png"),
        ("<p>Siswa membolos</p>", "kata terlarang: membolos"),
        ("<p>Status ALFA</p>", "kode sistem tampil: ALFA"),
        ("<p>BELUM_DIKETAHUI</p>", "kode sistem tampil: BELUM_DIKETAHUI"),
    ],
)
def test_each_problem_is_reported(html: str, finding: str) -> None:
    assert problems(GOOD.format(html), codes={"ALFA"}) == [finding]


def test_language_is_required() -> None:
    assert "html tanpa lang=id" in problems("<html><title>x</title><h1>x</h1></html>")


def test_contrast_matches_wcag_reference() -> None:
    assert contrast("#000000", "#ffffff") == pytest.approx(21)
    assert contrast("#777777", "#ffffff") == pytest.approx(4.48, abs=0.01)
