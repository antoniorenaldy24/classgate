"""Berkas XLSX (openpyxl) dan PDF (WeasyPrint) dari satu rekap.

Pemilik: RPL — RPL-13.
"""

from __future__ import annotations

from collections.abc import Sequence
from io import BytesIO
from typing import Any

from fastapi.templating import Jinja2Templates
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from classgate_hub.errors import ApiError
from classgate_hub.reports.service import KOLOM, Counts, Report

LABELS = [label for _, label in KOLOM]
_LINE = Side(style="thin", color="999999")
_BORDER = Border(left=_LINE, right=_LINE, top=_LINE, bottom=_LINE)


def _put(sheet: Worksheet, row: int, values: Sequence[Any], *, bold: bool = False) -> None:
    for column, value in enumerate(values, start=1):
        cell = sheet.cell(row=row, column=column, value=value)
        if isinstance(value, str):
            cell.data_type = "s"  # nama berawalan "=" bukan rumus
        cell.border = _BORDER
        cell.font = Font(bold=bold)
        cell.alignment = Alignment(vertical="top", wrap_text=True)
        if bold:
            cell.fill = PatternFill("solid", fgColor="E9ECEF")


def _numbers(counts: Counts) -> list[Any]:
    return [*counts.values, counts.total, counts.percent]


def _sheet(
    sheet: Worksheet, report: Report, title: str, head: Sequence[str], widths: Sequence[int]
) -> int:
    lines = [
        title,
        f"Kelas {report.kelas}, tahun ajaran {report.tahun_ajaran}. Wali kelas: "
        f"{report.wali_kelas or '-'}",
        f"{report.dari:%d-%m-%Y} s.d. {report.sampai:%d-%m-%Y}"
        + (f". Mata pelajaran: {report.mapel}" if report.mapel else ""),
    ]
    for number, text in enumerate(lines, start=1):
        cell = sheet.cell(row=number, column=1, value=text)
        cell.data_type = "s"
        cell.font = Font(bold=number == 1, size=14 if number == 1 else 11)
    _put(sheet, 5, head, bold=True)
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = "A6"
    sheet.print_title_rows = "5:5"
    sheet.page_setup.orientation = "landscape"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToHeight = 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    return 6


def to_xlsx(report: Report) -> bytes:
    """Dua lembar: rekap per siswa dan jurnal per sesi."""

    book = Workbook()
    tail = [*LABELS, "Jumlah sesi", "Hadir (%)"]
    sheet = book.active
    sheet.title = "Rekap siswa"
    row = _sheet(
        sheet,
        report,
        "Rekap kehadiran siswa",
        ["No", "NISN", "Nama", *tail],
        [5, 14, 32, *[11] * 9],
    )
    for number, student in enumerate(report.siswa, start=1):
        _put(sheet, row, [number, student.nisn, student.nama, *_numbers(student.counts)])
        row += 1
    _put(sheet, row, ["", "", "Jumlah", *_numbers(report.total)], bold=True)

    sheet = book.create_sheet("Jurnal per sesi")
    head = ["No", "Hari", "Tanggal", "Jam", "Mata pelajaran", "Guru", *LABELS]
    head += ["Jumlah siswa", "Hadir (%)", "Keterangan"]
    row = _sheet(
        sheet, report, "Jurnal kehadiran per sesi", head, [5, 9, 12, 13, 22, 26, *[11] * 9, 60]
    )
    for number, item in enumerate(report.sesi, start=1):
        values = [number, item.hari, item.tanggal, item.jam, item.mapel, item.guru]
        _put(sheet, row, [*values, *_numbers(item.counts), item.keterangan])
        sheet.cell(row=row, column=3).number_format = "DD-MM-YYYY"
        row += 1
    _put(sheet, row, [*[""] * 5, "Jumlah", *_numbers(report.total), ""], bold=True)
    stream = BytesIO()
    book.save(stream)
    return stream.getvalue()


def _no_fetch(url: str, *_: Any, **__: Any) -> Any:
    raise ValueError(f"laporan tidak memuat berkas luar: {url[:80]}")


def to_pdf(report: Report, templates: Jinja2Templates) -> bytes:
    """Cetak A4 mendatar."""

    try:
        from weasyprint import HTML  # butuh Pango; ada di image hub
    except OSError as error:
        raise ApiError(
            "PDF_TIDAK_TERSEDIA",
            "Pembuat PDF belum terpasang di hub. Gunakan XLSX.",
            status_code=503,
        ) from error
    page = templates.get_template("laporan_cetak.html").render(report=report, labels=LABELS)
    document: bytes = HTML(string=page, url_fetcher=_no_fetch).write_pdf()
    return document
