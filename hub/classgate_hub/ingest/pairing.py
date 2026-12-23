"""Pemasangan node baru dan penggantian node dengan kode sekali pakai.

Pemilik: ST — ST-07; layar RPL-14.
Rujukan: SSOT §8.6, §11.1.

Node pengganti memakai ID baru. Riwayat event node lama tetap ada dan tetap dapat
diperiksa dengan kunci lamanya.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final

from classgate_common.codes import random_code
from classgate_common.events import NODE_ID_PATTERN
from classgate_common.pairing import pairing_key, pairing_proof, proof_matches
from classgate_common.signing import public_key_from_base64
from classgate_common.timeutil import WIB, now_wib
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from classgate_hub.errors import ApiError
from classgate_hub.models import Kelas, Node, TemplateMeta
from classgate_hub.services.audit import record_audit

VALID_FOR: Final = timedelta(hours=24)


@dataclass(frozen=True)
class PairingCode:
    """Kode untuk ditampilkan sekali di layar Admin TI."""

    node_id: str
    kode: str
    berlaku_sampai: datetime


@dataclass(frozen=True)
class Paired:
    """Hasil pemasangan untuk node."""

    node_id: str
    kelas: str
    proof: str


def _new_id(session: Session, kelas_id: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", kelas_id.lower().removeprefix("kls-")).strip("-")
    base = f"node-{slug}"
    if re.fullmatch(NODE_ID_PATTERN, base) is None:
        base = f"node-{uuid.uuid4().hex[:8]}"
    candidate, number = base, 1
    while session.get(Node, candidate) is not None:
        number += 1
        candidate = f"{base}-{number}"
    return candidate


def issue_code(
    session: Session, kelas_id: str, *, replace: bool, actor: uuid.UUID, now: datetime | None = None
) -> PairingCode:
    """Buat kode pasang; kode lama untuk kelas ini langsung tidak berlaku.

    Node yang sedang bekerja tetap bekerja sampai penggantinya benar-benar terpasang.
    """

    kelas = session.scalar(select(Kelas).where(Kelas.id == kelas_id).with_for_update())
    if kelas is None:
        raise ApiError("KELAS_NOT_FOUND", "Kelas tidak ditemukan.", status_code=404)
    active = session.get(Node, kelas.node_id) if kelas.node_id else None
    if active is not None and active.pubkey_ed25519 is not None and not replace:
        raise ApiError(
            "KELAS_SUDAH_ADA_NODE",
            "Kelas sudah memiliki node. Pilih Ganti node bila perangkatnya rusak.",
            status_code=409,
        )
    node = session.scalar(
        select(Node).where(Node.kelas_id == kelas_id, Node.pubkey_ed25519.is_(None)).limit(1)
    )
    if node is None:
        node = Node(id=_new_id(session, kelas_id), kelas_id=kelas_id)
        session.add(node)
    code = random_code()
    node.kode_pasang_hash = pairing_key(code)
    node.kode_pasang_sampai = (now or now_wib()) + VALID_FOR
    session.flush()
    record_audit(
        session,
        aktor=actor,
        aksi="NODE_KODE_PASANG",
        objek=f"node:{node.id}",
        detail={"kelas_id": kelas_id, "menggantikan": active.id if active and replace else None},
    )
    session.commit()
    return PairingCode(node.id, code, node.kode_pasang_sampai)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=WIB)


def pair_node(
    session: Session,
    *,
    pubkey: str,
    nonce: str,
    proof: str,
    fingerprint: str,
    address: str | None = None,
    now: datetime | None = None,
) -> Paired:
    """Daftarkan kunci publik node yang membuktikan kode yang masih berlaku.

    Aman diulang oleh node yang sama bila balasan hub hilang di jalan.
    """

    try:
        raw = public_key_from_base64(pubkey).public_bytes(Encoding.Raw, PublicFormat.Raw)
    except ValueError:
        raise ApiError("PUBKEY_TIDAK_VALID", "Kunci publik tidak valid.", status_code=422) from None
    current = now or now_wib()
    candidates = session.scalars(
        select(Node).where(Node.kode_pasang_hash.is_not(None)).with_for_update()
    ).all()
    for node in candidates:
        key, until = node.kode_pasang_hash, node.kode_pasang_sampai
        if key is None or until is None or _aware(until) < current:
            continue
        expected = pairing_proof(key, "node", fingerprint=fingerprint, pubkey=pubkey, nonce=nonce)
        if not proof_matches(expected, proof):
            continue
        if node.pubkey_ed25519 not in {None, raw}:
            break  # kode sudah dipakai perangkat lain
        if node.pubkey_ed25519 is None:
            node = _reconnect(session, node, raw) or node
        if node.pubkey_ed25519 is None:
            _activate(session, node, raw, pubkey)
        node.alamat = address or node.alamat
        kelas = session.get(Kelas, node.kelas_id)
        reply = pairing_proof(key, "hub", fingerprint=fingerprint, pubkey=pubkey, nonce=nonce)
        session.commit()
        return Paired(node.id, kelas.nama_rombel if kelas else "", reply)
    session.rollback()
    raise ApiError(
        "KODE_PASANG_TIDAK_SAH",
        "Kode pasang salah, sudah dipakai, atau kedaluwarsa. Buat kode baru di layar Perangkat.",
        status_code=403,
    )


def _reconnect(session: Session, placeholder: Node, raw: bytes) -> Node | None:
    """Node yang sedang bekerja memakai kode baru, misalnya setelah sertifikat hub diganti.

    Perangkatnya sama, jadi ID, riwayat, dan template wajahnya dipertahankan.
    """

    owner = session.scalar(select(Node).where(Node.pubkey_ed25519 == raw))
    if owner is None:
        return None
    if owner.kelas_id != placeholder.kelas_id:
        raise ApiError(
            "PERANGKAT_SUDAH_TERDAFTAR",
            f"Perangkat ini sudah terdaftar sebagai {owner.id}. Pakai VM baru dari salinan bersih.",
            status_code=409,
        )
    owner.kode_pasang_hash = placeholder.kode_pasang_hash
    owner.kode_pasang_sampai = placeholder.kode_pasang_sampai
    session.delete(placeholder)
    session.flush()
    record_audit(
        session, aktor=None, aksi="NODE_SAMBUNG_ULANG", objek=f"node:{owner.id}", detail={}
    )
    return owner


def _activate(session: Session, node: Node, raw: bytes, pubkey: str) -> None:
    kelas = session.get(Kelas, node.kelas_id)
    if kelas is None:
        raise ApiError("KELAS_NOT_FOUND", "Kelas tidak ditemukan.", status_code=404)
    previous = session.get(Node, kelas.node_id) if kelas.node_id else None
    if previous is not None and previous.id != node.id:
        previous.kelas_id = None
        previous.perintah = [item for item in previous.perintah if item["status"] != "TERTUNDA"]
        # Template hanya ada di perangkat lama; siswa perlu enrolmen ulang.
        session.execute(
            update(TemplateMeta)
            .where(TemplateMeta.node_id == previous.id, TemplateMeta.dihapus_pada.is_(None))
            .values(dihapus_pada=now_wib())
        )
    node.pubkey_ed25519 = raw
    kelas.node_id = node.id
    session.flush()
    record_audit(
        session,
        aktor=None,
        aksi="NODE_DAFTAR",
        objek=f"node:{node.id}",
        detail={
            "kelas_id": kelas.id,
            "pubkey": pubkey,
            "menggantikan": previous.id if previous is not None and previous is not node else None,
        },
    )


__all__ = ["Paired", "PairingCode", "issue_code", "pair_node"]
