"""API dan layar W-03 Kartu Dukungan."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated

from classgate_common.enums import LevelEss, Peran, StatusHadir
from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from classgate_hub.auth.dependencies import (
    CurrentUser,
    ensure_csrf_token,
    require_csrf,
    require_permission,
    require_roles,
)
from classgate_hub.db import get_db
from classgate_hub.ess.rules import BATAS_L1, BATAS_L2, BATAS_L3
from classgate_hub.services.kartu_dukungan import (
    PANJANG_CATATAN_MAKS,
    JenisTindakLanjut,
    KartuDukungan,
    KartuDukunganService,
    RincianKartu,
    SkorMinggu,
    TindakLanjut,
)

router = APIRouter(tags=["ess"])

PENDAMPING = (Peran.WALI_KELAS, Peran.GURU_BK)
PEMBACA_AGREGAT = (Peran.KESISWAAN, Peran.KEPSEK)

DbSession = Annotated[Session, Depends(get_db)]
# Izin baca kartu_ess juga dimiliki Kesiswaan/Kepsek, tetapi hanya untuk agregat.
Pendamping = Annotated[CurrentUser, Depends(require_roles(*PENDAMPING))]
Pencatat = Annotated[CurrentUser, Depends(require_permission("kartu_ess", "update"))]
Pembaca = Annotated[CurrentUser, Depends(require_permission("kartu_ess", "read"))]
CsrfDep = Annotated[None, Depends(require_csrf)]

LABEL_LEVEL = {
    LevelEss.L0: "Tanpa kartu",
    LevelEss.L1: "Perhatian Awal",
    LevelEss.L2: "Dukungan Terfokus",
    LevelEss.L3: "Pendampingan Prioritas",
}
SARAN_LEVEL = {
    LevelEss.L0: "",
    LevelEss.L1: "Mulai dari sapaan ringan. Tanyakan kabar siswa sebelum membahas kehadiran.",
    LevelEss.L2: "Ajak siswa berbicara, lalu hubungi wali murid dengan bahasa yang santun.",
    LevelEss.L3: "Tawarkan konseling sukarela bersama Guru BK dan dengarkan kebutuhan siswa.",
}
LABEL_TINDAK_LANJUT = {
    JenisTindakLanjut.SAPAAN: "Sapaan ramah siswa",
    JenisTindakLanjut.KOMUNIKASI_WALI: "Komunikasi ke wali murid",
    JenisTindakLanjut.KONSELING_BK: "Konseling sukarela BK",
    JenisTindakLanjut.TIDAK_PERLU: "Tidak perlu tindak lanjut",
}
LABEL_STATUS = {StatusHadir.ALFA: "Alfa", StatusHadir.TERLAMBAT: "Terlambat"}
BULAN = ("Jan", "Feb", "Mar", "Apr", "Mei", "Jun", "Jul", "Agu", "Sep", "Okt", "Nov", "Des")

# Geometri grafik dalam satuan viewBox SVG.
LEBAR, TINGGI = 360, 200
KIRI, KANAN, ATAS, BAWAH = 18, 306, 18, 172
SUMBU_Y_MIN = Decimal("0.40")


class TindakLanjutBody(BaseModel):
    """Tindak lanjut Kartu Dukungan."""

    jenis: JenisTindakLanjut
    catatan: str | None = None


def _angka(nilai: Decimal, digit: int = 3) -> str:
    bulat = nilai.quantize(Decimal(1).scaleb(-digit), rounding=ROUND_HALF_UP)
    return str(bulat).replace(".", ",")


def _tanggal(nilai: date) -> str:
    return f"{nilai.day} {BULAN[nilai.month - 1]}"


def _label_jenis(jenis: str) -> str:
    try:
        return LABEL_TINDAK_LANJUT[JenisTindakLanjut(jenis)]
    except ValueError:
        return jenis


def _view_tindak_lanjut(item: TindakLanjut) -> dict[str, object]:
    return {
        "jenis": item.jenis,
        "jenis_label": _label_jenis(item.jenis),
        "catatan": item.catatan,
        "oleh": item.oleh,
        "pada": item.pada.isoformat(),
        "pada_label": f"{_tanggal(item.pada)} {item.pada.year}",
    }


def _view(kartu: KartuDukungan) -> dict[str, object]:
    return {
        "id": str(kartu.id),
        "siswa_id": kartu.siswa_id,
        "siswa_nama": kartu.siswa_nama,
        "kelas": kartu.kelas_nama,
        "minggu_iso": kartu.minggu_iso,
        "skor": float(kartu.skor),
        "skor_label": _angka(kartu.skor),
        "level": kartu.level.value,
        "level_label": LABEL_LEVEL[kartu.level],
        "n_efektif": kartu.n_efektif,
        "sesi_bermasalah": kartu.sesi_bermasalah,
        "tindak_lanjut": [_view_tindak_lanjut(item) for item in kartu.tindak_lanjut],
    }


def _grafik(riwayat: tuple[SkorMinggu, ...]) -> dict[str, object]:
    """Koordinat grafik garis skor; sumbu X memakai minggu kalender."""

    akhir = riwayat[-1].senin
    batas_atas = max(SUMBU_Y_MIN, max(item.skor for item in riwayat) * Decimal("1.15"))

    def pos_y(skor: Decimal) -> float:
        return round(BAWAH - float(skor / batas_atas) * (BAWAH - ATAS), 1)

    titik = []
    for item in riwayat:
        mundur = (akhir - item.senin).days // 7
        titik.append(
            {
                "x": round(KANAN - 6 - mundur * (KANAN - KIRI - 12) / 7, 1),
                "y": pos_y(item.skor),
                "minggu": _tanggal(item.senin),
                "skor": _angka(item.skor),
                "level": item.level.value,
                "n_efektif": item.n_efektif,
                "sesi": item.sesi_bermasalah,
                "diperbarui": item.diperbarui,
                "label_sumbu": mundur % 2 == 0,
            }
        )
    return {
        "lebar": LEBAR,
        "tinggi": TINGGI,
        "kiri": KIRI,
        "kanan": KANAN,
        "atas": ATAS,
        "bawah": BAWAH,
        "titik": titik,
        "garis": " ".join(f"{item['x']},{item['y']}" for item in titik),
        "ambang": [
            {"nama": nama, "nilai": _angka(nilai, 2), "y": pos_y(nilai)}
            for nama, nilai in (("L1", BATAS_L1), ("L2", BATAS_L2), ("L3", BATAS_L3))
        ],
    }


def _draf_pesan(rincian: RincianKartu, penulis: str) -> str | None:
    """Draf santun level L2 untuk Wali Kelas (C300 §7.5); tidak dikirim sistem."""

    kartu = rincian.kartu
    if kartu.level != LevelEss.L2 or not rincian.wali_kelas_pembaca:
        return None
    return (
        f"Yth. Bapak/Ibu wali dari {kartu.siswa_nama},\n\n"
        f"Saya {penulis}, wali kelas {kartu.kelas_nama}. Saya ingin menanyakan kabar "
        f"{kartu.siswa_nama}. Beberapa pekan terakhir ada sesi pelajaran yang belum dapat "
        "diikuti secara penuh. Bila ada hal yang bisa kami bantu dari sekolah, saya senang "
        "berbincang pada waktu yang nyaman bagi Bapak/Ibu.\n\n"
        f"Terima kasih.\n{penulis}"
    )


def _konteks(request: Request, **isi: object) -> dict[str, object]:
    return {
        "app_name": request.app.state.settings.app_name,
        "version": request.app.state.settings.app_version,
        "csrf_token": ensure_csrf_token(request),
        **isi,
    }


@router.get("/api/v1/ess/kartu")
def list_cards(db: DbSession, user: Pendamping) -> list[dict[str, object]]:
    """Kartu Dukungan terbuka sesuai kelas dan level peran."""

    return [_view(item) for item in KartuDukunganService(db).daftar(user)]


@router.post("/api/v1/ess/kartu/{kartu_id}/tindak-lanjut")
def add_follow_up(
    kartu_id: uuid.UUID,
    payload: TindakLanjutBody,
    db: DbSession,
    user: Pencatat,
    __: CsrfDep,
) -> dict[str, object]:
    """Catat tindak lanjut dan catatan privat."""

    return _view_tindak_lanjut(
        KartuDukunganService(db).catat_tindak_lanjut(
            user, kartu_id, jenis=payload.jenis, catatan=payload.catatan
        )
    )


@router.get("/ess", response_class=HTMLResponse, include_in_schema=False)
def cards_page(request: Request, db: DbSession, user: Pembaca) -> HTMLResponse:
    """Layar W-03: daftar kartu, atau agregat anonim bagi Kesiswaan/Kepsek."""

    service = KartuDukunganService(db)
    pendamping = bool(set(user.roles) & set(PENDAMPING))
    agregat = service.agregat() if set(user.roles) & set(PEMBACA_AGREGAT) else None
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="ess_cards.html",
        context=_konteks(
            request,
            pendamping=pendamping,
            dari_guru=bool(set(user.roles) & {Peran.GURU, Peran.WALI_KELAS}),
            items=[_view(item) for item in service.daftar(user)] if pendamping else [],
            ditahan=service.jumlah_ditahan(user) if pendamping else 0,
            agregat=agregat,
            label_level={level.value: label for level, label in LABEL_LEVEL.items()},
        ),
    )


@router.get("/ess/{kartu_id}", response_class=HTMLResponse, include_in_schema=False)
def card_page(
    kartu_id: uuid.UUID,
    request: Request,
    db: DbSession,
    user: Pendamping,
) -> HTMLResponse:
    """Layar W-03: rincian satu kartu."""

    rincian = KartuDukunganService(db).rincian(user, kartu_id)
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="ess_card.html",
        context=_konteks(
            request,
            item=_view(rincian.kartu),
            saran=SARAN_LEVEL[rincian.kartu.level],
            draf=_draf_pesan(rincian, user.nama),
            grafik=_grafik(rincian.riwayat),
            sesi=[
                {
                    "tanggal": _tanggal(item.tanggal),
                    "jam": item.mulai.strftime("%H.%M"),
                    "mapel": item.mapel,
                    "status": LABEL_STATUS[item.status_hadir],
                }
                for item in rincian.sesi
            ],
            pilihan=[(jenis.value, label) for jenis, label in LABEL_TINDAK_LANJUT.items()],
            catatan_maks=PANJANG_CATATAN_MAKS,
        ),
    )
