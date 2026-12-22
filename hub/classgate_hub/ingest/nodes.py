"""Registrasi node, antrean perintah, dan autentikasi permintaan node.

Pemilik: ST — ST-06, ST-07.
Rujukan: SSOT §8.6, §8.8, §11.1.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any, Final

from classgate_common.events import NODE_ID_PATTERN
from classgate_common.signing import (
    public_key_base64,
    public_key_from_base64,
    verify_request,
)
from classgate_common.timeutil import clock_skew_ms, format_timestamp, now_wib, parse_timestamp
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from sqlalchemy import select
from sqlalchemy.orm import Session

from classgate_hub.errors import ApiError
from classgate_hub.models import ConsentBiometrik, Kelas, Node, Siswa
from classgate_hub.services.audit import record_audit

REQUEST_TOLERANCE_MS: Final = 120_000.0
FINISHED_COMMANDS_KEPT: Final = 50
PENDING: Final = "TERTUNDA"
COMMAND_TYPES: Final = frozenset(
    {"ENROLL_START", "TEMPLATE_DELETE", "PQT_START", "PQT_STOP", "RELOAD_PROFILE"}
)
SCENARIOS: Final = frozenset({"S1", "S2", "S3", "S4", "S5", "S6", "S7"})


def node_public_key(node: Node) -> Ed25519PublicKey:
    """Kunci publik terdaftar; node tanpa kunci diperlakukan tidak dikenal."""

    if node.pubkey_ed25519 is None:
        raise ApiError("NODE_TIDAK_DIKENAL", "Node belum terdaftar.", status_code=401)
    return Ed25519PublicKey.from_public_bytes(node.pubkey_ed25519)


def get_node(session: Session, node_id: str, *, lock: bool = False) -> Node:
    """Ambil node terdaftar; ``lock`` menyerialkan batch dan versi konfigurasi."""

    statement = select(Node).where(Node.id == node_id)
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    node = session.scalar(statement)
    if node is None:
        raise ApiError("NODE_TIDAK_DIKENAL", "Node belum terdaftar.", status_code=401)
    node_public_key(node)
    return node


def verify_node_request(
    session: Session, node_id: str, *, path: str, timestamp: str, signature: str
) -> Node:
    """Periksa ``X-Node-Sig`` atas ``node_id|ts|path`` dengan toleransi 120 s."""

    node = get_node(session, node_id)
    if not verify_request(node_public_key(node), node_id, timestamp, path, signature):
        raise ApiError("TANDA_TANGAN_TIDAK_SAH", "Tanda tangan node tidak sah.", status_code=401)
    try:
        skew = clock_skew_ms(parse_timestamp(timestamp), now_wib())
    except ValueError:
        skew = REQUEST_TOLERANCE_MS + 1
    if skew > REQUEST_TOLERANCE_MS:
        raise ApiError("WAKTU_TIDAK_SAH", "Waktu permintaan node kedaluwarsa.", status_code=401)
    return node


def register_node(
    session: Session, *, node_id: str, kelas_id: str, pubkey: str, actor: uuid.UUID
) -> Node:
    """Daftarkan kunci publik node dan pasangkan dengan kelasnya."""

    if re.fullmatch(NODE_ID_PATTERN, node_id) is None:
        raise ApiError("NODE_ID_TIDAK_VALID", "Format ID node tidak valid.", status_code=422)
    try:
        key = public_key_from_base64(pubkey)
    except ValueError:
        raise ApiError("PUBKEY_TIDAK_VALID", "Kunci publik tidak valid.", status_code=422) from None
    kelas = session.get(Kelas, kelas_id)
    if kelas is None:
        raise ApiError("KELAS_NOT_FOUND", "Kelas tidak ditemukan.", status_code=404)
    node = session.get(Node, node_id)
    if node is not None and node.pubkey_ed25519 is not None:
        raise ApiError("NODE_SUDAH_ADA", "Node sudah terdaftar.", status_code=409)
    if kelas.node_id not in {None, node_id}:
        raise ApiError("KELAS_SUDAH_ADA_NODE", "Kelas sudah memiliki node.", status_code=409)
    if node is None:
        node = Node(id=node_id)
        session.add(node)
    node.kelas_id = kelas_id
    node.pubkey_ed25519 = key.public_bytes(Encoding.Raw, PublicFormat.Raw)
    session.flush()
    kelas.node_id = node_id
    record_audit(
        session,
        aktor=actor,
        aksi="NODE_DAFTAR",
        objek=f"node:{node_id}",
        detail={"kelas_id": kelas_id, "pubkey": public_key_base64(key)},
    )
    session.commit()
    return node


def has_active_consent(session: Session, siswa: Siswa) -> bool:
    """True bila siswa opt-in dan consent biometriknya masih AKTIF."""

    if not siswa.opt_in or not siswa.aktif:
        return False
    return (
        session.scalar(
            select(ConsentBiometrik.id).where(
                ConsentBiometrik.siswa_id == siswa.id,
                ConsentBiometrik.status_consent == "AKTIF",
            )
        )
        is not None
    )


def _command_args(session: Session, node: Node, type_: str, args: dict[str, Any]) -> dict[str, Any]:
    if type_ == "PQT_START":
        if args.get("skenario") not in SCENARIOS:
            raise ApiError("SKENARIO_TIDAK_VALID", "Skenario harus S1 sampai S7.", status_code=422)
        return {"skenario": args["skenario"]}
    if type_ not in {"ENROLL_START", "TEMPLATE_DELETE"}:
        return {}
    siswa = session.get(Siswa, str(args.get("siswa_id", "")))
    if siswa is None:
        raise ApiError("SISWA_NOT_FOUND", "Siswa tidak ditemukan.", status_code=404)
    if type_ == "TEMPLATE_DELETE":
        alasan = str(args.get("alasan") or "").strip()
        if not alasan:
            raise ApiError("ALASAN_WAJIB", "Alasan penghapusan wajib diisi.", status_code=422)
        return {"siswa_id": siswa.id, "alasan": alasan}
    if siswa.kelas_id != node.kelas_id or not has_active_consent(session, siswa):
        raise ApiError(
            "CONSENT_TIDAK_AKTIF",
            "Enrolmen hanya untuk siswa kelas ini dengan persetujuan aktif.",
            status_code=409,
        )
    return {"siswa_id": siswa.id}


def queue_command(
    session: Session,
    node_id: str,
    type_: str,
    args: dict[str, Any] | None,
    *,
    actor: uuid.UUID | None,
    commit: bool = True,
) -> dict[str, Any]:
    """Tambahkan perintah; node mengambilnya pada tarikan konfigurasi berikutnya."""

    if type_ not in COMMAND_TYPES:
        raise ApiError("PERINTAH_TIDAK_VALID", "Jenis perintah tidak dikenal.", status_code=422)
    node = session.scalar(select(Node).where(Node.id == node_id).with_for_update())
    if node is None:
        raise ApiError("NODE_NOT_FOUND", "Node tidak ditemukan.", status_code=404)
    command = {
        "cmd_id": f"cmd-{uuid.uuid4().hex}",
        "type": type_,
        "args": _command_args(session, node, type_, args or {}),
        "status": PENDING,
        "detail": None,
        "dibuat_pada": format_timestamp(now_wib()),
        "selesai_pada": None,
    }
    pending = [item for item in node.perintah if item["status"] == PENDING]
    finished = [item for item in node.perintah if item["status"] != PENDING]
    node.perintah = [*finished[-FINISHED_COMMANDS_KEPT:], *pending, command]
    record_audit(
        session,
        aktor=actor,
        aksi="NODE_PERINTAH",
        objek=f"node:{node_id}",
        detail={key: command[key] for key in ("cmd_id", "type", "args")},
    )
    if commit:
        session.commit()
    return command


def acknowledge_command(
    session: Session, node_id: str, cmd_id: str, *, status: str, detail: str | None
) -> None:
    """Simpan hasil perintah; ack berulang untuk perintah yang sama aman."""

    node = get_node(session, node_id, lock=True)
    commands = [dict(item) for item in node.perintah]
    target = next((item for item in commands if item["cmd_id"] == cmd_id), None)
    if target is None:
        raise ApiError("PERINTAH_NOT_FOUND", "Perintah tidak ditemukan.", status_code=404)
    if target["status"] == PENDING:
        moment: datetime = now_wib()
        target.update(status=status, detail=detail, selesai_pada=format_timestamp(moment))
        node.perintah = commands
        node.terakhir_terlihat = moment
        record_audit(
            session,
            aktor=None,
            aksi="NODE_PERINTAH_HASIL",
            objek=f"node:{node_id}",
            detail={"cmd_id": cmd_id, "type": target["type"], "status": status},
        )
    session.commit()


__all__ = [
    "PENDING",
    "acknowledge_command",
    "get_node",
    "has_active_consent",
    "node_public_key",
    "queue_command",
    "register_node",
    "verify_node_request",
]
