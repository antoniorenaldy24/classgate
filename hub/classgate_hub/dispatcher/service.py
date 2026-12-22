"""Dispatcher outbox PNC: SHADOW bawaan, kirim hanya pada mode LIVE.

Pemilik: ST — ST-13.
Rujukan: SSOT §3 (INV-07, INV-08, INV-09), §9.6.

Setiap baris diklaim dan di-commit sebelum dikirim. Bila hasil pengiriman tidak
diketahui, baris menjadi GAGAL dan tidak dikirim ulang, sehingga wali tidak
pernah menerima pesan ganda. Pesannya tetap ada di kotak masuk portal.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any, Final, Protocol

from classgate_common.enums import AlasanPnc, KeputusanPnc, StatusKirim
from classgate_common.timeutil import now_wib
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from classgate_hub.ingest.coverage import to_wib
from classgate_hub.models import Jadwal, NotifikasiOutbox, Sesi, Siswa, WaliMurid
from classgate_hub.pnc import PncEngine
from classgate_hub.settings import Settings

from .graph import GraphApiClient, SendRejected, SendUnknown, normalize_phone

RETRY_DELAYS: Final = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=15))
STALE_CLAIM: Final = timedelta(minutes=5)

logger = logging.getLogger("classgate_hub.dispatcher")


class MessageClient(Protocol):
    """Pengirim pesan templat."""

    def send(self, to: str, parameters: list[str]) -> str: ...


class Dispatcher:
    """Proses baris RELEASE. ``client=None`` berarti mode SHADOW."""

    def __init__(
        self,
        session: Session,
        client: MessageClient | None = None,
        *,
        portal_url: str = "",
        now: datetime | None = None,
    ) -> None:
        self.session = session
        self.client = client
        self.portal_url = portal_url
        self.now = now or now_wib()

    def run_once(self) -> int:
        """Proses semua pesan yang jatuh tempo; kembalikan jumlahnya."""

        self._close_stale_claims()
        ids = self.session.scalars(
            select(NotifikasiOutbox.id)
            .where(
                NotifikasiOutbox.keputusan_pnc == KeputusanPnc.RELEASE,
                NotifikasiOutbox.status_kirim == StatusKirim.MENUNGGU,
                NotifikasiOutbox.kirim_mulai_pada.is_(None),
                or_(
                    NotifikasiOutbox.coba_lagi_pada.is_(None),
                    NotifikasiOutbox.coba_lagi_pada <= self.now,
                ),
            )
            .order_by(NotifikasiOutbox.dibuat_pada)
        ).all()
        self.session.commit()
        return sum(self._process(outbox_id) for outbox_id in ids)

    def _close_stale_claims(self) -> None:
        """Hub mati di tengah kirim: hasilnya tidak diketahui, jadi jangan diulang."""

        closed = self.session.execute(
            update(NotifikasiOutbox)
            .where(
                NotifikasiOutbox.status_kirim == StatusKirim.MENUNGGU,
                NotifikasiOutbox.kirim_mulai_pada < self.now - STALE_CLAIM,
            )
            .values(status_kirim=StatusKirim.GAGAL)
            .execution_options(synchronize_session=False)
        )
        self.session.commit()
        count = getattr(closed, "rowcount", 0)
        if count:
            logger.error("%d pesan terputus saat dikirim; tidak diulang", count)

    def _claim(self, outbox_id: object) -> NotifikasiOutbox | None:
        claimed = self.session.execute(
            update(NotifikasiOutbox)
            .where(
                NotifikasiOutbox.id == outbox_id,
                NotifikasiOutbox.keputusan_pnc == KeputusanPnc.RELEASE,
                NotifikasiOutbox.status_kirim == StatusKirim.MENUNGGU,
                NotifikasiOutbox.kirim_mulai_pada.is_(None),
            )
            .values(kirim_mulai_pada=self.now)
            .execution_options(synchronize_session=False)
        )
        self.session.commit()
        if getattr(claimed, "rowcount", 0) != 1:
            return None
        return self.session.get(NotifikasiOutbox, outbox_id, populate_existing=True)

    def _process(self, outbox_id: object) -> int:
        row = self._claim(outbox_id)
        if row is None:
            return 0
        pnc = PncEngine(self.session, now=self.now)
        wali = self.session.get(WaliMurid, row.wali_id, populate_existing=True)
        if not pnc.within_hours():
            pnc.hold_outside_hours(row)
            row.kirim_mulai_pada = None
        elif wali is None or not wali.setuju_notif_wa:
            row.keputusan_pnc = KeputusanPnc.SKIP
            row.alasan_pnc = AlasanPnc.NO_CONSENT
            row.status_kirim = StatusKirim.SHADOW
            row.kirim_mulai_pada = None
        elif self.client is None:
            row.status_kirim = StatusKirim.SHADOW
            row.kirim_mulai_pada = None
        else:
            self._send(self.client, row, normalize_phone(wali.no_whatsapp))
        self.session.commit()
        return 1

    def _send(self, client: MessageClient, row: NotifikasiOutbox, phone: str | None) -> None:
        if phone is None:
            row.status_kirim = StatusKirim.GAGAL
            logger.warning("pesan %s gagal: nomor wali tidak valid", row.id)
            return
        parameters = self._parameters(row)
        # Jangan menahan transaksi basis data selama menunggu Graph API.
        self.session.commit()
        try:
            message_id = client.send(phone, parameters)
        except SendUnknown as exc:
            row.status_kirim = StatusKirim.GAGAL
            logger.error("pesan %s: hasil tidak diketahui (%s), tidak diulang", row.id, exc)
        except SendRejected as exc:
            self._schedule_retry(row, str(exc))
        else:
            row.status_kirim = StatusKirim.TERKIRIM
            row.wa_message_id = message_id
            row.dikirim_pada = self.now

    def _schedule_retry(self, row: NotifikasiOutbox, reason: str) -> None:
        if row.jumlah_retry >= len(RETRY_DELAYS):
            row.status_kirim = StatusKirim.GAGAL
            logger.error("pesan %s gagal setelah %d ulangan: %s", row.id, row.jumlah_retry, reason)
            return
        row.coba_lagi_pada = self.now + RETRY_DELAYS[row.jumlah_retry]
        row.jumlah_retry += 1
        row.kirim_mulai_pada = None
        logger.warning("pesan %s ditolak (%s), ulangan ke-%d", row.id, reason, row.jumlah_retry)

    def _parameters(self, row: NotifikasiOutbox) -> list[str]:
        siswa = self.session.get_one(Siswa, row.siswa_id)
        sesi = self.session.get_one(Sesi, row.sesi_id)
        jadwal = self.session.get_one(Jadwal, sesi.jadwal_id)
        return [
            siswa.nama,
            sesi.tanggal.strftime("%d-%m-%Y"),
            f"{to_wib(sesi.mulai):%H.%M} {jadwal.mapel}",
            self.portal_url,
        ]


def run_dispatcher(factory: sessionmaker[Session], settings: Settings) -> int:
    """Satu putaran sesuai ``NOTIFY_MODE``; LIVE tanpa kredensial lengkap ditolak."""

    if settings.notify_mode != "LIVE":
        with factory() as session:
            return Dispatcher(session).run_once()
    token = settings.whatsapp_access_token
    if token is None or not (
        token.get_secret_value() and settings.whatsapp_phone_number_id and settings.portal_url
    ):
        raise RuntimeError("NOTIFY_MODE=LIVE membutuhkan token, phone_number_id, dan PORTAL_URL")
    client = GraphApiClient(
        token=token.get_secret_value(),
        phone_number_id=settings.whatsapp_phone_number_id,
        version=settings.whatsapp_graph_version,
    )
    try:
        with factory() as session:
            return Dispatcher(session, client, portal_url=settings.portal_url).run_once()
    finally:
        client.close()


_STATUS: Final = {
    "sent": StatusKirim.TERKIRIM,
    "delivered": StatusKirim.DITERIMA,
    "read": StatusKirim.DIBACA,
    "failed": StatusKirim.GAGAL,
}
_ALLOWED_FROM: Final = {
    StatusKirim.TERKIRIM: frozenset[StatusKirim](),
    StatusKirim.DITERIMA: frozenset({StatusKirim.TERKIRIM}),
    StatusKirim.DIBACA: frozenset({StatusKirim.TERKIRIM, StatusKirim.DITERIMA}),
    StatusKirim.GAGAL: frozenset({StatusKirim.TERKIRIM}),
}


def _items(value: Any, key: str) -> Iterable[dict[str, Any]]:
    items = value.get(key) if isinstance(value, dict) else None
    return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def apply_webhook(session: Session, payload: Any) -> int:
    """Perbarui ``status_kirim`` dari webhook Meta; status tidak pernah mundur."""

    updated = 0
    for entry in _items(payload, "entry"):
        for change in _items(entry, "changes"):
            for item in _items(change.get("value"), "statuses"):
                target = _STATUS.get(str(item.get("status")))
                if target is None or not isinstance(item.get("id"), str):
                    continue
                row = session.scalar(
                    select(NotifikasiOutbox).where(NotifikasiOutbox.wa_message_id == item["id"])
                )
                if row is not None and row.status_kirim in _ALLOWED_FROM[target]:
                    row.status_kirim = target
                    updated += 1
    session.commit()
    return updated


__all__ = ["Dispatcher", "MessageClient", "apply_webhook", "run_dispatcher"]
