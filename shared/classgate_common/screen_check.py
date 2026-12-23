"""Pemeriksaan otomatis layar untuk uji RPL-18 (TC-32, TC-42, INV-15).

Dipakai uji hub dan node supaya keduanya diperiksa dengan aturan yang sama. Hanya membaca
HTML dari server: isi yang digambar skrip, urutan fokus, dan ukuran tombol tetap perlu
diperiksa di peramban.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection
from html.parser import HTMLParser
from typing import Final

FORBIDDEN_WORDS: Final = re.compile(r"\b(?:mem)?bolos\w*|\bpelanggar\b", re.IGNORECASE)

_VOID: Final = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "wbr"}
)
_NAMED: Final = frozenset({"a", "button", "input", "select", "textarea", "summary"})
_CODE: Final = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)*\b")


class _Element:
    def __init__(self, tag: str, attrs: dict[str, str]) -> None:
        self.tag = tag
        self.attrs = attrs
        self.text = ""
        self.in_label = False


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.elements: list[_Element] = []
        self.open: list[_Element] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        element = _Element(tag, {key: value or "" for key, value in attrs})
        element.in_label = any(item.tag == "label" for item in self.open)
        self.elements.append(element)
        if tag not in _VOID:
            self.open.append(element)

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self.open) - 1, -1, -1):
            if self.open[index].tag == tag:
                del self.open[index:]
                return

    def handle_data(self, data: str) -> None:
        if self.open and self.open[-1].tag in {"script", "style"}:
            return
        for element in self.open:
            element.text += data


def problems(html: str, *, codes: Collection[str] = ()) -> list[str]:
    """Masalah aksesibilitas dan istilah; ``codes`` adalah kode sistem yang tidak boleh tampil."""

    page = _Page()
    page.feed(html)
    found: list[str] = []
    by_tag: dict[str, list[_Element]] = {}
    for element in page.elements:
        by_tag.setdefault(element.tag, []).append(element)

    if not by_tag.get("html") or by_tag["html"][0].attrs.get("lang") != "id":
        found.append("html tanpa lang=id")
    if not any(item.text.strip() for item in by_tag.get("title", [])):
        found.append("tanpa judul halaman")
    for meta in by_tag.get("meta", []):
        if re.search(r"user-scalable\s*=\s*no|maximum-scale", meta.attrs.get("content", "")):
            found.append("perbesaran halaman dikunci")

    ids = Counter(item.attrs["id"] for item in page.elements if item.attrs.get("id"))
    found += [f"id ganda: {key}" for key, count in ids.items() if count > 1]
    labels = {
        item.attrs["for"]
        for item in by_tag.get("label", [])
        if item.attrs.get("for") and item.text.strip()
    }

    for element in page.elements:
        attrs = element.attrs
        if element.tag == "img" and "alt" not in attrs:
            found.append(f"img tanpa alt: {attrs.get('src', '')}")
        if element.tag == "th" and "scope" not in attrs:
            found.append(f"th tanpa scope: {element.text.strip()}")
        if element.tag not in _NAMED or attrs.get("type") == "hidden":
            continue
        named = bool(attrs.get("aria-label") or attrs.get("aria-labelledby"))
        if element.tag in {"a", "button", "summary"}:
            named = named or bool(element.text.strip())
        else:
            named = named or element.in_label or attrs.get("id") in labels
        if not named:
            found.append(f"{element.tag} tanpa nama: {attrs.get('id') or attrs.get('name') or '?'}")

    levels = [int(item.tag[1]) for item in page.elements if re.fullmatch(r"h[1-6]", item.tag)]
    if levels.count(1) != 1:
        found.append(f"h1 berjumlah {levels.count(1)}")
    found += [
        f"judul melompat dari h{before} ke h{after}"
        for before, after in zip(levels, levels[1:], strict=False)
        if after > before + 1
    ]

    text = by_tag["html"][0].text if by_tag.get("html") else ""
    found += [f"kata terlarang: {word}" for word in sorted(set(FORBIDDEN_WORDS.findall(text)))]
    shown = {word for word in _CODE.findall(text) if "_" in word or word in codes}
    found += [f"kode sistem tampil: {word}" for word in sorted(shown)]
    return found


def contrast(first: str, second: str) -> float:
    """Rasio kontras WCAG dua warna ``#rrggbb``."""

    def luminance(color: str) -> float:
        channels = [int(color[index : index + 2], 16) / 255 for index in (1, 3, 5)]
        linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

    light, dark = sorted((luminance(first), luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)
