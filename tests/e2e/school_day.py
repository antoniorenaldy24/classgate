"""Sekolah tiruan untuk uji e2e: hub dan node asli dengan jam yang dapat diputar.

Pemilik: RPL — RPL-19.
Rujukan: SSOT §9, §14, §16.8; contracts/fixtures/scenarios/README.md.

Yang diganti hanya jam dinding, kabel jaringan (TestClient), dan kamera (event buatan).
Impor, pemasangan node, sinkronisasi, penjadwal, dan tindakan guru, wali murid, serta
wali kelas memakai kode dan API yang sama dengan di sekolah.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, Final

import httpx
from apscheduler.schedulers.background import BackgroundScheduler
from classgate_common.enums import Peran
from classgate_common.timeutil import WIB, parse_timestamp
from classgate_hub.app import create_app
from classgate_hub.auth.service import create_user
from classgate_hub.scheduler.background import start_background_scheduler
from classgate_hub.settings import Settings
from classgate_node.pairing import pair
from classgate_node.sync import HubResponse, TransportError
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tools.sim.node_sim import SimNode

FIXTURES: Final = Path(__file__).resolve().parents[2] / "contracts" / "fixtures"
KELAS: Final = "kls-x1"
INSTALL_DAY: Final = date(2027, 1, 10)
"""Minggu, sehari sebelum hari pertama jadwal fixture."""
PIN: Final = "ab" * 32
PASSWORD: Final = "sandi-uji-menyeluruh"
MINUTE: Final = timedelta(minutes=1)
SECOND: Final = timedelta(seconds=1)
ZERO: Final = timedelta()
NODE_ON: Final = "06:40"
"""Node mengirim HEARTBEAT sejak sebelum jendela masuk sesi pertama."""
NODE_OFF: Final = "15:40"
FREQUENT_JOBS: Final = frozenset({"session-tick", "whatsapp-dispatch"})
IMPORT_FILES: Final = {
    "guru": "guru.csv",
    "kelas": "kelas.csv",
    "siswa": "siswa.csv",
    "wali": "wali_murid.csv",
    "jadwal": "jadwal.csv",
}


def at(day: date, clock: str) -> datetime:
    """``at(hari, "07:03")`` dalam WIB."""

    return datetime.combine(day, time.fromisoformat(clock), tzinfo=WIB)


def shifted_schedule(weeks: int) -> list[dict[str, str]]:
    """Jadwal fixture satu minggu, diulang ``weeks`` minggu dengan pola ID yang sama."""

    result = []
    for week in range(weeks):
        shift = timedelta(weeks=week)
        for row in _rows("jadwal.csv"):
            day = date.fromisoformat(row["tanggal"]) + shift
            result.append(
                row
                | {
                    "sesi_id": f"ses-{day:%Y%m%d}-{row['sesi_id'].rsplit('-', 1)[1]}",
                    "tanggal": day.isoformat(),
                    "mulai": (datetime.fromisoformat(row["mulai"]) + shift).isoformat(),
                    "selesai": (datetime.fromisoformat(row["selesai"]) + shift).isoformat(),
                }
            )
    return result


def _rows(name: str) -> list[dict[str, str]]:
    text = (FIXTURES / "impor" / name).read_text(encoding="utf-8")
    return list(csv.DictReader(io.StringIO(text)))


def _csv(rows: list[dict[str, str]]) -> bytes:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode()


@dataclass(frozen=True)
class Lesson:
    """Satu sesi pada jadwal yang diimpor."""

    guru_id: str
    mulai: datetime
    selesai: datetime


class Clock:
    """Jam dinding yang hanya maju bila diminta."""

    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def monotonic(self) -> float:
        return self.now.timestamp()


class Link:
    """Jaringan node ke hub; ``online=False`` berarti kabel dicabut."""

    def __init__(self, app: FastAPI) -> None:
        self.http = TestClient(app)
        self.online = True

    def request(
        self, method: str, path: str, *, headers: Mapping[str, str], body: bytes | None = None
    ) -> HubResponse:
        if not self.online:
            raise TransportError("jaringan putus")
        reply = self.http.request(method, path, headers=dict(headers), content=body)
        return HubResponse(reply.status_code, reply.content, dict(reply.headers))


class Person:
    """Satu orang yang memakai aplikasi lewat akunnya sendiri."""

    def __init__(self, app: FastAPI, username: str, password: str) -> None:
        self.http = TestClient(app)
        self.password = password
        reply = self.http.post(
            "/api/v1/auth/login", json={"username": username, "password": password}
        )
        assert reply.status_code == 200, reply.text
        self._signed_in(reply)
        if reply.json()["wajib_ganti_sandi"]:
            self.ok("POST", "auth/sandi", {"sandi_lama": password, "sandi_baru": PASSWORD})
            self.password = PASSWORD

    @classmethod
    def guardian(cls, app: FastAPI, code: str, username: str) -> Person:
        """Wali murid mengaktifkan portal dengan kode di suratnya."""

        person = cls.__new__(cls)
        person.http, person.password = TestClient(app), PASSWORD
        body = {"kode": code, "username": username, "password": PASSWORD}
        reply = person.http.post("/api/v1/portal/auth/aktivasi", json=body)
        assert reply.status_code == 200, reply.text
        person._signed_in(reply)
        return person

    def _signed_in(self, reply: httpx.Response) -> None:
        self.http.headers["X-CSRF-Token"] = reply.json()["csrf_token"]

    def call(self, method: str, path: str, body: Any = None, **options: Any) -> httpx.Response:
        return self.http.request(method, f"/api/v1/{path}", json=body, **options)

    def ok(self, method: str, path: str, body: Any = None, **options: Any) -> Any:
        """Permintaan yang wajib berhasil."""

        reply = self.call(method, path, body, **options)
        assert reply.is_success, f"{method} {path}: {reply.status_code} {reply.text}"
        return reply.json() if reply.content else None


class School:
    """Kelas X-1 dari fixture J-03 yang sudah terpasang dan siap dipakai."""

    def __init__(
        self,
        folder: Path,
        clock: Clock,
        database_url: str,
        prepare: Callable[[FastAPI], None],
        *,
        weeks: int = 1,
    ) -> None:
        self.clock = clock
        self.app = create_app(
            Settings(
                _env_file=None,
                database_url=database_url,
                environment="test",
                log_level="CRITICAL",
                session_cookie_secure=False,
                hub_cert_fingerprint=PIN,
                hub_url="192.168.1.10",
                upload_dir=str(folder / "unggahan"),
            )
        )
        prepare(self.app)
        with self.session() as session:
            create_user(
                session, username="admin", password=PASSWORD, nama="Admin", roles=[Peran.ADMIN_TI]
            )
        self.admin = Person(self.app, "admin", PASSWORD)
        files = {
            key: (name, (FIXTURES / "impor" / name).read_bytes(), "text/csv")
            for key, name in IMPORT_FILES.items()
        }
        schedule = shifted_schedule(weeks)
        files["jadwal"] = ("jadwal.csv", _csv(schedule), "text/csv")
        self.lessons = {
            row["sesi_id"]: Lesson(row["guru_id"], moment(row["mulai"]), moment(row["selesai"]))
            for row in schedule
        }
        self.imported = self.admin.ok("POST", "admin/impor", files=files)
        assert self.imported["gagal"] == []
        self._passwords = {row["username"]: row["sandi_awal"] for row in self.imported["akun"]}
        # Formulir kertas dicatat Admin TI; tanpa ini kamera tidak boleh mengenali siswa.
        agreed = [row["siswa_id"] for row in _rows("siswa.csv") if row["opt_in"] == "true"]
        recorded = self.admin.ok("POST", "admin/consent", {"siswa_ids": agreed})
        assert recorded == {"dicatat": len(agreed)}
        self._usernames = {row["guru_id"]: row["username"] for row in _rows("guru.csv")}
        self._people: dict[str, Person] = {}
        self._guardians: dict[str, Person] = {}

        self.link = Link(self.app)
        code = self.admin.ok("POST", "admin/nodes/kode", {"kelas_id": KELAS})["kode"]
        pair(
            folder / "node-x1",
            "192.168.1.10",
            code,
            address="192.168.1.21",
            fingerprint=lambda _: PIN,
            transport=lambda *_: self.link,
        )
        self.node = SimNode(1, folder, self.link, monotonic=clock.monotonic)
        # Ketahanan saat listrik putus diuji di test_reliability; di sini cukup cepat.
        self.node.database.query("PRAGMA synchronous=OFF")

        # Penjadwal asli, tetapi jam uji yang menentukan kapan tugasnya berjalan.
        self.scheduler: BackgroundScheduler = start_background_scheduler(self.app)
        self.scheduler.pause()
        self._next = {
            job.id: job.trigger.get_next_fire_time(None, clock.now)
            for job in self.scheduler.get_jobs()
        }
        self._pending: list[tuple[datetime, Callable[[], object]]] = []

    def session(self) -> Any:
        return self.app.state.session_factory()

    def close(self) -> None:
        self.scheduler.shutdown(wait=False)
        self.node.close()
        self.app.state.db_engine.dispose()

    # --- waktu ------------------------------------------------------------------

    def when(self, moment: datetime, action: Callable[[], object]) -> None:
        """Rencanakan satu kejadian; dijalankan tepat pada waktunya."""

        self._pending.append((moment, action))
        self._pending.sort(key=lambda item: item[0])

    def _run_jobs(self) -> None:
        for job in self.scheduler.get_jobs():
            due = self._next[job.id]
            if due is not None and due <= self.clock.now:
                job.func()  # putaran yang terlewat digabung, sama seperti coalesce=True
                self._next[job.id] = job.trigger.get_next_fire_time(None, self.clock.now + SECOND)

    def _step(self, moment: datetime, *, hub: bool = True) -> None:
        while self._pending and self._pending[0][0] <= moment:
            due, action = self._pending.pop(0)
            self.clock.now = max(self.clock.now, due)
            action()
        self.clock.now = moment
        if hub:
            self._run_jobs()

    def _next_stop(self, step: timedelta) -> tuple[datetime, bool]:
        """Perhentian berikutnya, dan apakah node sedang menyala."""

        now = self.clock.now
        on, off = at(now.date(), NODE_ON), at(now.date(), NODE_OFF)
        if on <= now < off and now.isoweekday() <= 5:
            return now + step, True
        wake = on if now < on else on + timedelta(days=1)
        while wake.isoweekday() > 5:
            wake += timedelta(days=1)
        jobs = [due for key, due in self._next.items() if due and key not in FREQUENT_JOBS]
        return min(wake, *jobs), False

    def run_until(
        self, end: datetime, *, step: timedelta = MINUTE, hub_every: timedelta = MINUTE
    ) -> None:
        """Putar waktu sampai ``end``.

        Pada jam sekolah node mencatat kabar setiap ``step``, lalu mengirimnya dan hub
        menjalankan tugasnya setiap ``hub_every``. Di luar itu waktu melompat ke tugas hub
        berikutnya, misalnya pukul 02.00 dan 05.00.
        """

        while self.clock.now < end:
            stop, node_on = self._next_stop(step)
            stop = min(stop, end)
            hub = (
                not node_on or stop == end or (stop - at(stop.date(), "00:00")) % hub_every == ZERO
            )
            if node_on:
                self.node.heartbeat()
                if hub:
                    self.node.service.tick()
            self._step(stop, hub=hub)
        self.sync()

    # --- orang ------------------------------------------------------------------

    def teacher(self, guru_id: str) -> Person:
        """Guru yang masuk memakai sandi awal dari hasil impor."""

        if guru_id not in self._people:
            username = self._usernames[guru_id]
            self._people[guru_id] = Person(self.app, username, self._passwords[username])
        return self._people[guru_id]

    def guardian(self, siswa_id: str) -> Person:
        """Wali murid yang mengaktifkan portal dari surat berkode."""

        if siswa_id not in self._guardians:
            [letter] = self.admin.ok(
                "POST", "admin/kode-aktivasi", {"kelas_id": KELAS, "siswa_id": siswa_id}
            )
            self._guardians[siswa_id] = Person.guardian(
                self.app, letter["kode"], f"wali.{siswa_id}"
            )
        return self._guardians[siswa_id]

    # --- kejadian ---------------------------------------------------------------

    def camera(self, event_type: str, payload: dict[str, Any]) -> None:
        """Satu event dari kamera kelas; tersinkron pada giliran node berikutnya."""

        self.node.emitter.emit(event_type, payload)

    def cross(self, siswa_id: str) -> None:
        self.node.cross(siswa_id)

    def sync(self) -> None:
        """Dorong semua event tanpa menunggu giliran."""

        self.node.client.push()

    def verify(
        self,
        sesi_id: str,
        *,
        hitung_kepala: int | None = None,
        audit: Iterable[Mapping[str, Any]] = (),
        hadir: Iterable[str] = (),
        tidak_hadir: Iterable[str] = (),
        ditandai: Iterable[str] = (),
    ) -> httpx.Response:
        """Guru membuka layar verifikasi, menjawab yang wajib, lalu menyimpan.

        Siswa opt-out yang tidak disebut dijawab tidak hadir. Tanpa ``hitung_kepala`` guru
        menekan "Sesuai", yaitu angka hadir menurut layar sesudah jawabannya dihitung.
        """

        teacher = self.teacher(self.lessons[sesi_id].guru_id)
        self.sync()
        view = teacher.ok("GET", f"sesi/{sesi_id}/kehadiran")
        teacher.ok("GET", f"sesi/{sesi_id}/audit")
        answers = dict.fromkeys(tidak_hadir, False) | dict.fromkeys(hadir, True)
        rows = {row["siswa_id"]: row for row in view["siswa"]}
        for siswa_id, row in rows.items():
            waiting = row["status_hadir"] in {"BELUM_DIKETAHUI", "T1_KONFIRMASI"}
            if waiting and not row["opt_in"]:
                answers.setdefault(siswa_id, False)
        audit, marked = [dict(item) for item in audit], list(ditandai)
        if hitung_kepala is None:
            present = {key for key, row in rows.items() if row["status_hadir"] == "HADIR"}
            present -= {key for key, ada in answers.items() if not ada} | set(marked)
            present |= {key for key, ada in answers.items() if ada}
            present -= {item["siswa_id"] for item in audit if not item["ada"]}
            hitung_kepala = len(present)
        return teacher.call(
            "POST",
            f"sesi/{sesi_id}/verifikasi",
            {
                "hitung_kepala": hitung_kepala,
                "audit": audit,
                "konfirmasi": [{"siswa_id": key, "hadir": ada} for key, ada in answers.items()],
                "siswa_tidak_hadir": marked,
                "konfirmasi_ulang": True,
            },
        )

    def request_leave(self, siswa_id: str, kategori: str, sesi_ids: list[str]) -> str:
        """Wali murid mengajukan izin lewat portal dengan berkas bukti."""

        day = f"{sesi_ids[0][4:8]}-{sesi_ids[0][8:10]}-{sesi_ids[0][10:12]}"
        guardian = self.guardian(siswa_id)
        reply = guardian.http.post(
            "/api/v1/portal/izin",
            data={
                "siswa_id": siswa_id,
                "kategori_izin": kategori,
                "mulai": day,
                "selesai": day,
                "cakupan": "SESI",
                "sesi_ids": sesi_ids,
            },
            files={"berkas": ("surat.pdf", b"%PDF-1.4 surat uji", "application/pdf")},
        )
        assert reply.status_code == 200, reply.text
        return str(reply.json()["id"])

    def decide_leave(self, izin_id: str, keputusan: str) -> None:
        """Wali kelas memutuskan izin."""

        self.teacher("guru-01").ok("POST", f"izin/{izin_id}/keputusan", {"keputusan": keputusan})


def scenario(name: str, part: str) -> Any:
    """Isi satu berkas skenario emas."""

    path = FIXTURES / "scenarios" / name / f"{part}.json"
    return json.loads(path.read_text(encoding="utf-8"))


def moment(value: str) -> datetime:
    return parse_timestamp(value).astimezone(WIB)
