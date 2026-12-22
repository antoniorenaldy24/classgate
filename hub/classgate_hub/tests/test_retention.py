"""Retensi ESS per semester dan lampiran izin per tahun ajaran (SSOT §10.3)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from classgate_common.enums import KategoriIzin, LevelEss
from classgate_hub.models import (
    Base,
    Kelas,
    PengajuanIzin,
    SinyalEss,
    Siswa,
)
from classgate_hub.retention import purge_attachments, purge_past_semesters
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session


@pytest.fixture
def session() -> Iterator[Session]:
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as value:
        value.add(Kelas(id="kls-x1", nama_rombel="X-1", tahun_ajaran="2026/2027"))
        value.flush()
        value.add(Siswa(id="sis-0101", nisn="0099000001", nama="Siswa Uji", kelas_id="kls-x1"))
        value.commit()
        yield value
    engine.dispose()


def test_only_past_semesters_are_deleted(session: Session) -> None:
    for week, semester in (("2026-W50", "2026/2027-1"), ("2027-W02", "2026/2027-2")):
        session.add(
            SinyalEss(
                siswa_id="sis-0101",
                minggu_iso=week,
                semester=semester,
                skor_ewma=0.1,
                n_efektif=20,
                sesi_bermasalah=1,
                level_ess=LevelEss.L1,
                status_kartu="DIBUKA",
            )
        )
    session.commit()
    assert purge_past_semesters(session, date(2026, 12, 31)) == 1
    assert session.scalars(select(SinyalEss.semester)).all() == ["2026/2027-1"]
    assert purge_past_semesters(session, date(2027, 1, 1)) == 1


def test_attachments_last_one_school_year(session: Session, tmp_path: Path) -> None:
    folder = tmp_path / "izin"
    folder.mkdir()
    outside = tmp_path / "lain.pdf"
    paths = [folder / "lama.pdf", folder / "baru.pdf", outside]
    days = [date(2027, 6, 30), date(2027, 7, 1), date(2027, 1, 5)]
    for path, day in zip(paths, days, strict=True):
        path.write_bytes(b"%PDF-uji")
        session.add(
            PengajuanIzin(
                siswa_id="sis-0101",
                kategori_izin=KategoriIzin.SAKIT,
                mulai=day,
                selesai=day,
                berkas_path=str(path),
                berkas_sha256="ab" * 32,
            )
        )
    session.commit()
    assert purge_attachments(session, str(tmp_path), date(2027, 6, 30)) == 0
    assert purge_attachments(session, str(tmp_path), date(2027, 7, 1)) == 2
    assert [path.exists() for path in paths] == [False, True, True]  # di luar folder tidak disentuh
    rows = session.scalars(select(PengajuanIzin)).all()
    assert len(rows) == 3 and all(row.berkas_sha256 for row in rows)
