"""W-04: rekap kehadiran dan ekspor PDF/XLSX.

Pemilik: RPL — RPL-13.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Annotated, Literal

from classgate_common.timeutil import now_wib
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy.orm import Session

from classgate_hub.api.web import render
from classgate_hub.auth.dependencies import CurrentUser, ensure_csrf_token, require_permission
from classgate_hub.db import get_db
from classgate_hub.errors import ApiError
from classgate_hub.reports import ReportService, to_pdf, to_xlsx
from classgate_hub.reports.files import LABELS
from classgate_hub.services.audit import record_audit

router = APIRouter(tags=["laporan"])

DbSession = Annotated[Session, Depends(get_db)]
Reader = Annotated[CurrentUser, Depends(require_permission("laporan", "read"))]

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.get(
    "/api/v1/laporan",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}, XLSX: {}}}},
    operation_id="eksporLaporan",
    summary="Ekspor rekap kehadiran satu kelas",
)
def export_report(
    request: Request,
    session: DbSession,
    user: Reader,
    kelas: str,
    dari: date,
    sampai: date,
    format: Literal["pdf", "xlsx"] = "xlsx",
) -> Response:
    """Unduh rekap; setiap ekspor tercatat di log audit."""

    report = ReportService(session).build(user, kelas, dari, sampai)
    if format == "pdf":
        content, media = to_pdf(report, request.app.state.templates), "application/pdf"
    else:
        content, media = to_xlsx(report), XLSX
    record_audit(
        session,
        aktor=user.id,
        aksi="LAPORAN_DIEKSPOR",
        objek=f"kelas:{kelas}",
        detail={"dari": dari.isoformat(), "sampai": sampai.isoformat(), "format": format},
    )
    session.commit()
    name = re.sub(r"[^A-Za-z0-9-]+", "-", report.kelas).strip("-") or "kelas"
    filename = f"rekap-{name}-{dari:%Y%m%d}-{sampai:%Y%m%d}.{format}"
    return Response(
        content,
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/laporan", response_class=HTMLResponse, include_in_schema=False)
def report_screen(
    request: Request,
    session: DbSession,
    user: Reader,
    kelas: str | None = None,
    dari: date | None = None,
    sampai: date | None = None,
) -> HTMLResponse:
    """Layar W-04; tanpa pilihan, bulan berjalan untuk kelas pertama."""

    service = ReportService(session)
    classes = service.classes(user)
    today = now_wib().date()
    start, end = dari or today.replace(day=1), sampai or today
    chosen = kelas or (classes[0].id if classes else None)
    report, problem = None, "" if classes else "Belum ada kelas yang dapat direkap akun ini."
    if chosen is not None:
        try:
            report = service.build(user, chosen, start, end)
        except ApiError as error:
            if error.status_code == 403:
                raise
            problem = error.message
    return render(
        request,
        "laporan.html",
        kelas_pilihan=classes,
        terpilih=chosen,
        dari=start.isoformat(),
        sampai=end.isoformat(),
        report=report,
        masalah=problem,
        labels=LABELS,
        csrf_token=ensure_csrf_token(request),
    )
