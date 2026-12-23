"""Isi basis data hub kosong dengan sekolah fiktif untuk simulasi dan uji beban.

Pemilik: ST — ST-12.
Rujukan: SSOT §12; TASKS.md ST-12, ST-17.

ID mengikuti pola fixture: kelas pertama ``kls-x1`` berisi ``sis-0101`` dst.
Semua nama, NISN, dan nomor telepon adalah data buatan.
"""

from __future__ import annotations

import argparse
import os
from collections.abc import Sequence
from datetime import date, datetime, time, timedelta
from typing import Final

from classgate_common.enums import Peran, StatusConsent
from classgate_common.timeutil import WIB, now_wib
from classgate_hub.auth.service import create_user
from classgate_hub.db import create_engine_for, create_session_factory
from classgate_hub.models import (
    ConsentBiometrik,
    Guru,
    Jadwal,
    Kelas,
    Siswa,
    SiswaWali,
    WaliMurid,
)
from classgate_hub.settings import Settings
from sqlalchemy import select
from sqlalchemy.orm import Session

ADMIN: Final = "sim-admin"
SESSIONS_PER_DAY: Final = 4
SESSION_LENGTH: Final = timedelta(minutes=45)
GRADES: Final = ("x", "xi", "xii")
MAX_CLASSES: Final = 90


def class_code(number: int) -> str:
    """Kode kelas ke-``number`` (mulai 1): x1..x30, xi1..xi30, xii1..xii30."""

    if not 1 <= number <= MAX_CLASSES:
        raise ValueError(f"nomor kelas harus 1..{MAX_CLASSES}")
    grade, index = divmod(number - 1, 30)
    return f"{GRADES[grade]}{index + 1}"


def student_id(kelas: int, number: int) -> str:
    """ID siswa ke-``number`` di kelas ke-``kelas``."""

    return f"sis-{kelas:02d}{number:02d}"


def teacher_username(kelas: int) -> str:
    """Akun guru sekaligus wali kelas ke-``kelas``."""

    return f"sim-guru-{kelas:02d}"


def seed_school(
    session: Session,
    *,
    classes: int,
    password: str,
    students: int = 36,
    opt_out: int = 2,
    first_day: date | None = None,
    first_lesson: time = time(7, 0),
) -> None:
    """Buat kelas, siswa, wali, consent, guru, jadwal tiap hari, dan akun."""

    if session.scalar(select(Siswa.id).limit(1)) is not None:
        raise ValueError("basis data sudah berisi siswa; simulasi hanya untuk basis data kosong")
    day = first_day or now_wib().date()
    create_user(
        session, username=ADMIN, password=password, nama="Admin Simulasi", roles=[Peran.ADMIN_TI]
    )
    for kelas in range(1, classes + 1):
        code, username = class_code(kelas), teacher_username(kelas)
        guru_id, kelas_id = f"guru-{kelas:02d}", f"kls-{code}"
        user = create_user(
            session,
            username=username,
            password=password,
            nama=f"Guru Simulasi {kelas}",
            roles=[Peran.GURU, Peran.WALI_KELAS],
        )
        session.add(Guru(id=guru_id, nama=f"Guru Simulasi {kelas}", pengguna_id=user.id))
        session.flush()
        session.add(
            Kelas(
                id=kelas_id,
                nama_rombel=code.upper(),
                tahun_ajaran="2026/2027",
                wali_kelas_id=guru_id,
            )
        )
        session.flush()
        numbers = range(1, students + 1)
        for number in numbers:
            siswa_id, serial = student_id(kelas, number), kelas * 100 + number
            session.add(
                Siswa(
                    id=siswa_id,
                    nisn=f"0088{serial:06d}",
                    nama=f"Siswa Simulasi {kelas:02d}-{number:02d}",
                    kelas_id=kelas_id,
                    opt_in=number <= students - opt_out,
                )
            )
            session.add(
                WaliMurid(
                    id=siswa_id.replace("sis", "wali"),
                    nama=f"Wali Simulasi {kelas:02d}-{number:02d}",
                    no_whatsapp=f"+62800{serial:07d}",
                )
            )
        session.flush()
        for number in numbers:
            siswa_id = student_id(kelas, number)
            wali_id = siswa_id.replace("sis", "wali")
            session.add(SiswaWali(siswa_id=siswa_id, wali_id=wali_id, hubungan="WALI"))
            if number <= students - opt_out:
                session.add(
                    ConsentBiometrik(
                        siswa_id=siswa_id,
                        wali_id=wali_id,
                        status_consent=StatusConsent.AKTIF,
                        tgl_berlaku=datetime.combine(day, time(), tzinfo=WIB),
                    )
                )
        for weekday in range(1, 8):
            for lesson in range(SESSIONS_PER_DAY):
                start = datetime.combine(day, first_lesson) + lesson * SESSION_LENGTH
                session.add(
                    Jadwal(
                        id=f"jdw-{code}-{weekday}-{lesson + 1}",
                        kelas_id=kelas_id,
                        hari=weekday,
                        jam_ke=lesson + 1,
                        mulai=start.time(),
                        selesai=(start + SESSION_LENGTH).time(),
                        mapel=f"Mapel {lesson + 1}",
                        guru_id=guru_id,
                        reset_sebelum=lesson in {0, 2},
                        berlaku_dari=day - timedelta(days=1),
                        berlaku_sampai=day + timedelta(days=30),
                    )
                )
    session.commit()


def main(argv: Sequence[str] | None = None) -> int:
    """Isi ``DATABASE_URL``; sandi akun simulasi dari ``SIM_PASSWORD``."""

    parser = argparse.ArgumentParser(prog="python -m tools.sim.school", description=__doc__)
    parser.add_argument("--classes", type=int, default=30)
    parser.add_argument("--students", type=int, default=36)
    parser.add_argument("--first-lesson", type=time.fromisoformat, default=time(7, 0))
    options = parser.parse_args(argv)
    password = os.environ.get("SIM_PASSWORD", "")
    if len(password) < 12:
        parser.error("isi SIM_PASSWORD, minimal 12 karakter")
    settings = Settings()
    if settings.environment == "production":
        parser.error("simulasi tidak boleh mengisi basis data produksi")
    engine = create_engine_for(settings)
    try:
        with create_session_factory(engine)() as session:
            seed_school(
                session,
                classes=options.classes,
                students=options.students,
                password=password,
                first_lesson=options.first_lesson,
            )
    except ValueError as exc:
        parser.error(str(exc))
    finally:
        engine.dispose()
    print(f"{options.classes} kelas x {options.students} siswa. Akun: {ADMIN}, sim-guru-01, ...")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
