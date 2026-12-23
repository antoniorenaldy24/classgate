"""API node-hub (kontrak sync) dan API admin node.

Pemilik: ST — ST-06, ST-07.
Rujukan: SSOT §8.6, §8.8; contracts/sync.openapi.yaml.
"""

from __future__ import annotations

from datetime import datetime
from ipaddress import IPv4Address
from typing import Annotated, Any, Literal

from classgate_common.events import NODE_ID_PATTERN
from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from classgate_hub.auth.dependencies import CurrentUser, require_csrf, require_permission
from classgate_hub.db import get_db
from classgate_hub.errors import ApiError
from classgate_hub.ingest.config import build_config
from classgate_hub.ingest.effects import EventEffects
from classgate_hub.ingest.nodes import (
    acknowledge_command,
    queue_command,
    register_node,
    verify_node_request,
)
from classgate_hub.ingest.pairing import issue_code, pair_node
from classgate_hub.ingest.service import IngestService
from classgate_hub.models import KarantinaEvent, Node, TiketKoreksi

router = APIRouter(prefix="/api/v1")

DbSession = Annotated[Session, Depends(get_db)]
CsrfDep = Annotated[None, Depends(require_csrf)]
NodeId = Annotated[str, Path(alias="id", pattern=NODE_ID_PATTERN)]
AdminRead = Annotated[CurrentUser, Depends(require_permission("node_parameter_impor", "read"))]
AdminCreate = Annotated[CurrentUser, Depends(require_permission("node_parameter_impor", "create"))]


def require_node(
    request: Request,
    db: DbSession,
    node_id: NodeId,
    x_node_sig: Annotated[str, Header()],
    x_node_ts: Annotated[str, Header()],
) -> str:
    """Autentikasi perangkat: tanda tangan Ed25519 atas ``node_id|ts|path``."""

    verify_node_request(
        db, node_id, path=request.url.path, timestamp=x_node_ts, signature=x_node_sig
    )
    return node_id


AuthenticatedNode = Annotated[str, Depends(require_node)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SyncBatch(StrictModel):
    """Batch event; isi tiap event diperiksa ChainVerifier agar yang rusak dikarantina."""

    node_id: str = Field(pattern=NODE_ID_PATTERN)
    events: list[dict[str, Any]] = Field(max_length=200)


class SyncAck(BaseModel):
    ack_seq: int


class CommandAck(StrictModel):
    status: Literal["SELESAI", "GAGAL"]
    detail: str | None = Field(default=None, max_length=500)


class NodeCreate(StrictModel):
    node_id: str = Field(pattern=NODE_ID_PATTERN)
    kelas_id: str = Field(min_length=1)
    pubkey: str = Field(min_length=1, max_length=64)


class PairingCodeCreate(StrictModel):
    kelas_id: str = Field(min_length=1)
    ganti: bool = False


class PairingCodeView(BaseModel):
    node_id: str
    kode: str
    berlaku_sampai: datetime
    alamat_hub: str


class PairingRequest(StrictModel):
    pubkey: str = Field(min_length=1, max_length=64)
    nonce: str = Field(pattern=r"^[0-9a-f]{32}$")
    bukti: str = Field(pattern=r"^[0-9a-f]{64}$")
    alamat: IPv4Address | None = None


class PairingReply(BaseModel):
    node_id: str
    kelas: str
    bukti: str


class CommandCreate(StrictModel):
    type: str
    args: dict[str, Any] = Field(default_factory=dict)


class CommandView(BaseModel):
    cmd_id: str
    type: str
    args: dict[str, Any]
    status: str
    detail: str | None
    dibuat_pada: str
    selesai_pada: str | None


class NodeView(BaseModel):
    node_id: str
    kelas_id: str | None
    versi_software: str | None
    terakhir_terlihat: datetime | None
    config_version: int
    last_seq: int
    perintah: list[CommandView]


class QuarantineView(BaseModel):
    id: int
    node_id: str
    alasan: str
    jumlah_event: int
    diterima_pada: datetime
    ditangani_pada: datetime | None


class TicketView(BaseModel):
    id: str
    node_id: str | None
    jenis: str
    isi: str
    status: str
    pada: datetime


def _node_view(node: Node) -> NodeView:
    return NodeView(
        node_id=node.id,
        kelas_id=node.kelas_id,
        versi_software=node.versi_software,
        terakhir_terlihat=node.terakhir_terlihat,
        config_version=node.config_version,
        last_seq=node.last_seq,
        perintah=[CommandView(**item) for item in node.perintah],
    )


@router.post("/sync/events", response_model=SyncAck, tags=["sync"])
def sync_events(
    request: Request,
    body: SyncBatch,
    db: DbSession,
    x_node_id: Annotated[str, Header(pattern=NODE_ID_PATTERN)],
) -> Any:
    """Terima batch event. Keasliannya dijamin tanda tangan tiap event."""

    if x_node_id != body.node_id:
        raise ApiError("NODE_ID_BERBEDA", "X-Node-Id berbeda dari isi batch.", status_code=400)
    result = IngestService(db).ingest(body.node_id, body.events)
    if result.quarantine_id is not None:
        return JSONResponse({"quarantine_id": result.quarantine_id}, status_code=422)
    if result.expected_seq is not None:
        return JSONResponse({"expected_seq": result.expected_seq}, status_code=409)
    EventEffects(db, hooks=request.app.state.scheduler_hooks).apply(
        body.node_id, [*result.replayed, *result.accepted]
    )
    return {"ack_seq": result.ack_seq}


def _fingerprint(request: Request) -> str:
    text = request.app.state.settings.hub_cert_fingerprint.lower().replace(":", "")
    if len(text) != 64:
        raise ApiError(
            "SIDIK_JARI_BELUM_DIISI",
            "Hub belum mengetahui sidik jari sertifikatnya. Jalankan ulang infra/setup-hub.sh.",
            status_code=409,
        )
    return str(text)


@router.post("/nodes/pasang", response_model=PairingReply, tags=["sync"])
def pair(body: PairingRequest, request: Request, db: DbSession) -> PairingReply:
    """Pasang node baru. Autentikasinya bukti kode sekali pakai dari Admin TI."""

    result = pair_node(
        db,
        pubkey=body.pubkey,
        nonce=body.nonce,
        proof=body.bukti,
        fingerprint=_fingerprint(request),
        address=str(body.alamat) if body.alamat else None,
    )
    return PairingReply(node_id=result.node_id, kelas=result.kelas, bukti=result.proof)


@router.post("/admin/nodes/kode", response_model=PairingCodeView, status_code=201, tags=["admin"])
def create_pairing_code(
    body: PairingCodeCreate, request: Request, db: DbSession, user: AdminCreate, _: CsrfDep
) -> PairingCodeView:
    """Kode pasang 24 jam untuk satu kelas; ditampilkan sekali."""

    _fingerprint(request)
    code = issue_code(db, body.kelas_id, replace=body.ganti, actor=user.id)
    return PairingCodeView(
        node_id=code.node_id,
        kode=code.kode,
        berlaku_sampai=code.berlaku_sampai,
        alamat_hub=request.app.state.settings.hub_url or request.url.netloc,
    )


@router.get("/nodes/{id}/config", tags=["config"])
def node_config(
    node_id: AuthenticatedNode,
    db: DbSession,
    since: Annotated[int | None, Query(ge=0)] = None,
) -> Response:
    """Konfigurasi node; 304 bila ``since`` sudah versi terbaru."""

    config = build_config(db, node_id)
    if since == config["config_version"]:
        return Response(status_code=304)
    return JSONResponse(config)


@router.post("/nodes/{id}/commands/{cmd_id}/ack", status_code=204, tags=["command"])
def ack_command(node_id: AuthenticatedNode, cmd_id: str, body: CommandAck, db: DbSession) -> None:
    """Catat hasil perintah dari node."""

    acknowledge_command(db, node_id, cmd_id, status=body.status, detail=body.detail)


@router.get("/admin/nodes", response_model=list[NodeView], tags=["admin"])
def list_nodes(db: DbSession, _: AdminRead) -> list[NodeView]:
    """Daftar node beserta perintahnya."""

    return [_node_view(node) for node in db.scalars(select(Node).order_by(Node.id)).all()]


@router.post("/admin/nodes", response_model=NodeView, status_code=201, tags=["admin"])
def create_node(body: NodeCreate, db: DbSession, user: AdminCreate, _: CsrfDep) -> NodeView:
    """Daftarkan node memakai kunci publik dari ``classgate-node init``."""

    return _node_view(
        register_node(
            db, node_id=body.node_id, kelas_id=body.kelas_id, pubkey=body.pubkey, actor=user.id
        )
    )


@router.post(
    "/admin/nodes/{id}/perintah", response_model=CommandView, status_code=201, tags=["admin"]
)
def create_command(
    node_id: NodeId, body: CommandCreate, db: DbSession, user: AdminCreate, _: CsrfDep
) -> CommandView:
    """Antrekan perintah untuk node."""

    return CommandView(**queue_command(db, node_id, body.type, body.args, actor=user.id))


@router.get("/admin/karantina", response_model=list[QuarantineView], tags=["admin"])
def list_quarantine(db: DbSession, _: AdminRead) -> list[QuarantineView]:
    """100 batch karantina terbaru, tanpa isi event."""

    rows = db.scalars(select(KarantinaEvent).order_by(KarantinaEvent.id.desc()).limit(100)).all()
    return [
        QuarantineView(
            id=row.id,
            node_id=row.node_id,
            alasan=row.alasan,
            jumlah_event=len(row.batch),
            diterima_pada=row.diterima_pada,
            ditangani_pada=row.ditangani_pada,
        )
        for row in rows
    ]


@router.get("/admin/tiket", response_model=list[TicketView], tags=["admin"])
def list_tickets(db: DbSession, _: AdminRead) -> list[TicketView]:
    """100 tiket PERANGKAT dan INTEGRITAS terbaru; tiket koreksi siswa tidak ikut."""

    rows = db.scalars(
        select(TiketKoreksi)
        .where(TiketKoreksi.jenis.in_(["PERANGKAT", "INTEGRITAS"]))
        .order_by(TiketKoreksi.pada.desc())
        .limit(100)
    ).all()
    return [
        TicketView(
            id=str(row.id),
            node_id=row.node_id,
            jenis=row.jenis,
            isi=row.isi,
            status=row.status,
            pada=row.pada,
        )
        for row in rows
    ]
