"""Rangkaian layanan node dan watchdog pipeline.

Pemilik: ST — ST-18.
Rujukan: SSOT §5.2, §7; C300 §5.6.

Pencatatan kehadiran adalah jalur kritis. Sinkronisasi, lampu, dan FallbackAPI
berjalan di thread sendiri, sehingga kegagalannya tidak menghentikan pencatatan.
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Protocol

from classgate_common.config import NodeCommand
from classgate_common.events import EventType

from . import __version__
from .cli import DEFAULT_DATA_DIR
from .enroll import EnrollmentConsentError, EnrollmentMode, EnrollmentSession
from .fallback import FallbackServer, LocalVerification, create_fallback_app, ensure_certificate
from .health import HealthMonitor, HealthSettings
from .identity import DATABASE_NAME, IdentityError, load_identity
from .indicator import build_indicator
from .interfaces import Frame
from .store import EncryptedTemplateStore, EventStore, NodeDatabase, StoreEmitter
from .sync import (
    ConfigSync,
    HubTransport,
    NodeRuntimeContext,
    PinnedHubTransport,
    SyncClient,
    SyncService,
    template_delete_handler,
)
from .sync.client import ClockMonitor
from .sync.config import DEFERRED
from .vision.models import ModelsUnavailable, VisionModels, load_models
from .vision.pipeline import VisionPipeline
from .vision.quality import QualityGate
from .vision.source import OpenCVFrameSource

NO_FRAME_RESTART_S: Final = 30.0
STUCK_S: Final = 60.0
"""Batas menunggu thread kamera yang lama; OpenCV dapat menahan baca sampai 30 s."""
CRASH_WAIT_S: Final = 5.0
RELOAD_WAIT_S: Final = 10.0
ENROLL_TIMEOUT_S: Final = 120.0
SUPERVISE_S: Final = 1.0

logger = logging.getLogger("classgate_node.runner")


class ConfigurationError(Exception):
    """Konfigurasi lokal salah; memulai ulang layanan tidak akan membantu."""


class PipelineStuck(Exception):
    """Thread kamera tidak dapat dihentikan; proses harus dimulai ulang."""


@dataclass(frozen=True)
class NodeSettings:
    """Pengaturan lokal dari berkas lingkungan node."""

    data_dir: Path
    hub_url: str
    camera_url: str = field(repr=False)
    hub_fingerprint: str | None = None
    led_url: str | None = None
    led_token: str | None = field(default=None, repr=False)
    fallback_hosts: tuple[str, ...] = ()
    model_manifest: Path = Path("models/manifest.yaml")

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> NodeSettings:
        """Baca variabel lingkungan; ``ConfigurationError`` bila ada yang wajib kosong."""

        missing = [key for key in ("HUB_URL", "CAMERA_RTSP_URL") if not env.get(key)]
        if missing:
            raise ConfigurationError("wajib diisi: " + ", ".join(missing))
        hosts = (item.strip() for item in env.get("FALLBACK_HOSTS", "").split(","))
        return cls(
            data_dir=Path(env.get("NODE_DATA_DIR") or DEFAULT_DATA_DIR),
            hub_url=env["HUB_URL"],
            camera_url=env["CAMERA_RTSP_URL"],
            hub_fingerprint=env.get("HUB_CERT_FINGERPRINT") or None,
            led_url=env.get("LED_URL") or None,
            led_token=env.get("LED_TOKEN") or None,
            fallback_hosts=tuple(item for item in hosts if item),
            model_manifest=Path(env.get("MODEL_MANIFEST") or "models/manifest.yaml"),
        )


class Source(Protocol):
    """Sumber frame yang dapat ditutup dari thread lain."""

    def frames(self) -> Iterator[Frame]: ...

    def close(self) -> None: ...


class Pipeline(Protocol):
    """Bagian ``VisionPipeline`` yang dipakai worker."""

    active_tracks: Any

    def process_frame(self, frame: Frame) -> object: ...

    def finish(self) -> object: ...


@dataclass
class EnrollJob:
    """Satu perintah ``ENROLL_START`` yang sedang berjalan."""

    cmd_id: str
    session: EnrollmentSession
    deadline: float


class VisionWorker:
    """Satu thread yang membaca kamera dan menjalankan pipeline atau enrolmen."""

    def __init__(
        self,
        *,
        source: Source,
        health: HealthMonitor,
        build_pipeline: Callable[[], Pipeline | None],
        on_enrolled: Callable[[str, str, str | None], None],
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._source = source
        self._health = health
        self._build = build_pipeline
        self._on_enrolled = on_enrolled
        self._monotonic = monotonic
        self._reload_at: float | None = None
        self._closing = False
        self._job: EnrollJob | None = None
        self.last_frame = monotonic()
        self._thread = threading.Thread(target=self._run, name="vision", daemon=True)

    def start(self) -> None:
        """Mulai membaca kamera."""

        self._thread.start()

    def reload(self) -> None:
        """Rangkai ulang pipeline saat tidak ada lintasan aktif, paling lama 10 s."""

        if self._reload_at is None:
            self._reload_at = self._monotonic()

    def enroll(self, job: EnrollJob) -> bool:
        """Jalankan enrolmen; False bila masih ada enrolmen lain."""

        if self._job is not None or self._closing or not self.alive:
            return False
        self._job = job
        return True

    @property
    def alive(self) -> bool:
        """True selama thread berjalan."""

        return self._thread.is_alive()

    def stop(self, timeout: float) -> bool:
        """Tutup kamera; True bila thread selesai dalam ``timeout`` detik."""

        self._closing = True
        self._source.close()
        self._thread.join(timeout)
        return not self._thread.is_alive()

    def _run(self) -> None:
        pipeline: Pipeline | None = None
        try:
            pipeline = self._build()
            for frame in self._source.frames():
                if self._closing:
                    break
                self.last_frame = self._monotonic()
                self._health.observe(frame)
                if self._job is not None:
                    self._enroll_frame(self._job, frame)
                    continue
                if self._reload_at is not None:
                    waited = self._monotonic() - self._reload_at
                    if pipeline is None or not pipeline.active_tracks or waited > RELOAD_WAIT_S:
                        self._reload_at = None
                        if pipeline is not None:
                            pipeline.finish()
                        pipeline = self._build()
                if pipeline is not None:
                    pipeline.process_frame(frame)
        except Exception:
            # Runner memulai ulang worker yang mati.
            logger.exception("pipeline berhenti")
            self._health.set_fault("pipeline berhenti karena galat")
        finally:
            if self._job is not None:
                self._finish_job(self._job, "GAGAL", "kamera berhenti saat enrolmen")
            if pipeline is not None:
                try:
                    pipeline.finish()
                except Exception:
                    logger.exception("lintasan terakhir gagal diselesaikan")

    def _enroll_frame(self, job: EnrollJob, frame: Frame) -> None:
        try:
            result = job.session.process_frame(frame)
            if result is None and self._monotonic() < job.deadline:
                return
            result = result or job.session.finish()
        except Exception as exc:
            logger.exception("enrolmen gagal")
            self._finish_job(job, "GAGAL", type(exc).__name__)
            return
        if result.enrolled:
            weak = ", ".join(pose.value for pose in result.weak_poses)
            detail = f"tersimpan, tetapi sebaiknya diulang; pose lemah: {weak}" if weak else None
            self._finish_job(job, "SELESAI", detail)
        else:
            poses = ", ".join(pose.value for pose in result.missing_poses)
            self._finish_job(job, "GAGAL", f"waktu habis; pose belum lengkap: {poses}")

    def _finish_job(self, job: EnrollJob, status: str, detail: str | None) -> None:
        self._job = None
        self._on_enrolled(job.cmd_id, status, detail)


class NodeService:
    """Semua modul node dalam satu proses."""

    def __init__(
        self,
        settings: NodeSettings,
        *,
        transport: HubTransport | None = None,
        source_factory: Callable[[], Source] | None = None,
        models: VisionModels | None = None,
        fallback_port: int | None = 8443,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.settings = settings
        self._monotonic = monotonic
        path = settings.data_dir / DATABASE_NAME
        if not path.exists():
            raise ConfigurationError("node belum diinisialisasi; jalankan classgate-node init")
        try:
            hub = transport or PinnedHubTransport(settings.hub_url, settings.hub_fingerprint)
            self.indicator = build_indicator(settings.led_url, settings.led_token)
        except ValueError as exc:
            raise ConfigurationError(str(exc)) from exc
        self.database = NodeDatabase(path)
        try:
            self.identity = load_identity(settings.data_dir, self.database)
        except IdentityError as exc:
            self.database.close()
            raise ConfigurationError(str(exc)) from exc
        clock = ClockMonitor()
        self.store = EventStore(self.database, self.identity.node_id, self.identity.private_key)
        self.emitter = StoreEmitter(
            self.store, clock_suspect=clock.suspect, on_emit=lambda kind: self.sync.notify(kind)
        )
        self.templates = EncryptedTemplateStore(
            self.database, self.identity.template_key, self.emitter
        )
        self.runtime = NodeRuntimeContext(self.database)
        self.models = models
        self.config = ConfigSync(
            self.database,
            self.identity,
            hub,
            self.emitter,
            self.runtime,
            handlers={
                "TEMPLATE_DELETE": template_delete_handler(self.templates),
                "ENROLL_START": self._start_enrollment,
                "RELOAD_PROFILE": lambda _: self._apply_config(),
            },
            clock_monitor=clock,
            on_applied=self._apply_config,
        )
        client = SyncClient(self.store, self.identity, hub, clock_monitor=clock)
        self.sync = SyncService(client, self.config)
        self.health = HealthMonitor(
            self.emitter,
            skew_ms=lambda: clock.skew_ms,
            data_dir=settings.data_dir,
            monotonic=monotonic,
        )
        self._source_factory = source_factory or self._camera
        self._fallback_port = fallback_port
        self._fallback: FallbackServer | None = None
        self._threads: list[threading.Thread] = []
        self._stop = threading.Event()
        self.worker: VisionWorker | None = None
        self.restarts = 0
        self._apply_config()

    # --- konfigurasi ----------------------------------------------------------

    def _apply_config(self) -> None:
        """Teruskan ambang, profil, dan jadwal baru ke modul yang berjalan."""

        if self.runtime.config_version is None:
            return
        profile = self.runtime.placement_profile()
        values: dict[str, Any] = {
            key: self.runtime.optional_param(key)
            for key in ("occluded_max_mean", "occluded_max_std", "moved_min_similarity")
        }
        self.health.configure(
            HealthSettings(
                **values,
                edge_reference_hex=self.runtime.edge_reference(),
                roi=profile["roi"],
                masker=profile["masker"],
            )
        )
        if self.worker is not None:
            self.worker.reload()

    def _load_models(self) -> VisionModels:
        if self.models is None:
            tau_pad = float(self.runtime.param("tau_pad"))
            self.models = load_models(self.settings.model_manifest, tau_pad=tau_pad)
            self.templates.model_version = self.models.recognizer.model_version
        return self.models

    def _build_pipeline(self) -> Pipeline | None:
        """Pipeline siap pakai, atau None beserta alasan DEGRADED."""

        reason = None
        if self.runtime.config_version is None:
            reason = "konfigurasi hub belum pernah diterima"
        elif int(self.runtime.placement_profile()["versi"]) < 1:
            reason = "profil penempatan belum ada; jalankan PQT"
        if reason is None:
            try:
                models = self._load_models()
            except ModelsUnavailable as exc:
                reason = str(exc)
        self.health.set_fault(reason)
        if reason is not None:
            logger.error("pencatatan kehadiran mati: %s", reason)
            return None
        return VisionPipeline.from_runtime(
            runtime=self.runtime,
            detector=models.detector,
            recognizer=models.recognizer,
            pad=models.pad,
            template_store=self.templates,
            emitter=self.emitter,
            indicator=self.indicator,
        )

    def _camera(self) -> Source:
        def number(key: str, default: int) -> int:
            return int(self.runtime.optional_param(key) or default)

        return OpenCVFrameSource(
            self.settings.camera_url,
            proc_width=number("proc_width", 1280),
            proc_height=number("proc_height", 720),
            proc_fps=number("proc_fps", 12),
        )

    # --- perintah hub ---------------------------------------------------------

    def _start_enrollment(self, command: NodeCommand) -> object:
        models = self._load_models()
        roster = [
            {"siswa_id": row["siswa_id"], "opt_in": bool(row["opt_in"])}
            for row in self.database.query("SELECT siswa_id, opt_in FROM roster")
        ]
        quality = {
            key: self.runtime.param(key)
            for key in ("min_face_px", "max_yaw_deg", "max_pitch_deg", "min_sharpness", "n_min")
        }
        mode = EnrollmentMode(
            roster=roster,
            detector=models.detector,
            recognizer=models.recognizer,
            pad=models.pad,
            template_store=self.templates,
            emitter=self.emitter,
            quality_gate=QualityGate.from_parameters(quality),
            tau_pad=self.runtime.param("tau_pad"),
            tau_match=self.runtime.param("tau_match"),
        )
        try:
            session = mode.begin({"type": command.type, "args": command.args})
        except EnrollmentConsentError as exc:
            raise ValueError("siswa belum memiliki persetujuan aktif") from exc
        job = EnrollJob(command.cmd_id, session, self._monotonic() + ENROLL_TIMEOUT_S)
        if self.worker is None or not self.worker.enroll(job):
            raise RuntimeError("kamera belum siap atau enrolmen lain sedang berjalan")
        return DEFERRED

    # --- siklus hidup ---------------------------------------------------------

    def start(self) -> None:
        """Mulai semua thread."""

        self.emitter.emit(
            EventType.NODE_START.value,
            {"versi_software": __version__, "alasan": "layanan dimulai"},
        )
        self._start_worker()
        for name, target in (("sync", self.sync.run), ("health", self.health.run)):
            thread = threading.Thread(target=target, args=(self._stop,), name=name, daemon=True)
            thread.start()
            self._threads.append(thread)
        if self._fallback_port is not None:
            try:
                self._start_fallback(self._fallback_port)
            except (OSError, ValueError):
                logger.exception("FallbackAPI gagal dimulai")

    def _start_fallback(self, port: int) -> None:
        certificate, key = ensure_certificate(self.settings.data_dir, self.settings.fallback_hosts)
        verification = LocalVerification(self.database, self.runtime, self.emitter)
        app = create_fallback_app(self.runtime, verification)
        self._fallback = FallbackServer(app, certificate, key, port=port)
        self._fallback.start()

    def _start_worker(self) -> None:
        self.worker = VisionWorker(
            source=self._source_factory(),
            health=self.health,
            build_pipeline=self._build_pipeline,
            on_enrolled=self.config.complete,
            monotonic=self._monotonic,
        )
        self.worker.start()

    def supervise(self) -> None:
        """Mulai ulang pipeline yang mati atau 30 s tanpa frame."""

        worker = self.worker
        assert worker is not None
        idle = self._monotonic() - worker.last_frame
        if idle < (NO_FRAME_RESTART_S if worker.alive else CRASH_WAIT_S):
            return
        logger.warning("pipeline dimulai ulang setelah %.0f s tanpa frame", idle)
        if not worker.stop(STUCK_S):
            raise PipelineStuck("thread kamera tidak berhenti")
        self.restarts += 1
        self._start_worker()

    def run(self, stop: threading.Event) -> None:
        """Berjalan sampai ``stop``; memberi tanda hidup ke systemd tiap detik."""

        self.start()
        notify_systemd("READY=1")
        try:
            while not stop.wait(SUPERVISE_S):
                self.supervise()
                notify_systemd("WATCHDOG=1")
        finally:
            notify_systemd("STOPPING=1")
            self.close()

    def close(self) -> None:
        """Hentikan thread lalu tutup basis data."""

        self._stop.set()
        if self.worker is not None:
            self.worker.stop(5)
        if self._fallback is not None:
            self._fallback.stop()
        for thread in self._threads:
            thread.join(timeout=5)
        self.indicator.close()
        self.database.close()


def notify_systemd(message: str) -> None:
    """Kirim ``sd_notify`` bila layanan dijalankan systemd."""

    address = os.environ.get("NOTIFY_SOCKET")
    if not address or not hasattr(socket, "AF_UNIX"):
        return
    if address.startswith("@"):
        address = "\0" + address[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as connection:
            connection.sendto(message.encode(), address)
    except OSError:
        logger.warning("sd_notify gagal")


__all__ = [
    "ConfigurationError",
    "NodeService",
    "NodeSettings",
    "PipelineStuck",
    "VisionWorker",
    "notify_systemd",
]
