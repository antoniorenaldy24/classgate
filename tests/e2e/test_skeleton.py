"""J-04: gambar kamera menjadi angka di layar guru.

Kamera, pendeteksi wajah, PAD, dan model pengenal diganti tiruan karena model belum ada
(SC-17). Pelacakan, garis pintu, keputusan, template terenkripsi, sinkronisasi, dan hub asli.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta

import numpy as np
from classgate_common.timeutil import format_timestamp
from classgate_hub.models import PlacementProfile
from classgate_node.fakes import FakeIndicator
from classgate_node.interfaces import FaceBox, Frame
from classgate_node.store import EncryptedTemplateStore
from classgate_node.vision.detector import FakeFaceDetector
from classgate_node.vision.pad import FakePad
from classgate_node.vision.pipeline import VisionPipeline
from classgate_node.vision.recognize import FakeRecognizer

from .school_day import INSTALL_DAY, KELAS, School, at

MODEL = "tiruan-v1"
WALK, PAUSE = 20, 15
FRAME_TIME = timedelta(milliseconds=100)
WIDTH, HEIGHT = 640, 480


def template(number: int) -> np.ndarray:
    """Vektor wajah buatan; setiap siswa tegak lurus terhadap yang lain."""

    return np.eye(8)[number]


class Door:
    """FrameSource tiruan: siswa berjalan melewati pintu satu per satu.

    Gambarnya derau acak; tidak ada wajah asli dan tidak ada yang ditulis ke disk.
    """

    def __init__(self, school: School, people: list[np.ndarray]) -> None:
        self.school = school
        self.people = people
        self.image = np.random.default_rng(7).integers(
            20, 235, size=(HEIGHT, WIDTH, 3), dtype=np.uint8
        )
        self.person = 0
        self.step = 0

    def frames(self) -> Iterator[Frame]:
        for index in range(len(self.people) * (WALK + PAUSE)):
            self.person, self.step = divmod(index, WALK + PAUSE)
            self.school.clock.now += FRAME_TIME
            yield Frame(
                image=np.roll(self.image, index * 7, axis=1),
                ts=format_timestamp(self.school.clock.now),
                index=index,
                dropped_before=0,
            )

    def healthy(self) -> bool:
        return True

    def faces(self, _: Frame) -> list[FaceBox]:
        if self.step >= WALK:
            return []
        x, y, w, h = WIDTH / 2, 90.0 + 16.0 * self.step, 120.0, 156.0
        eyes, mouth = y - 0.14 * h, y + 0.22 * h
        return [
            FaceBox(
                x=x - w / 2,
                y=y - h / 2,
                w=w,
                h=h,
                score=0.95,
                landmarks=(
                    (x - 0.20 * w, eyes),
                    (x + 0.20 * w, eyes),
                    (x, (eyes + mouth) / 2),
                    (x - 0.14 * w, mouth),
                    (x + 0.14 * w, mouth),
                ),
            )
        ]

    def embed(self, _: np.ndarray) -> np.ndarray:
        return self.people[self.person].reshape(1, -1)


def test_skeleton(school: School) -> None:
    with school.session() as session:
        session.add(
            PlacementProfile(
                node_id=school.node.node_id,
                versi=1,
                status="LULUS",
                isi_json={
                    "versi": 1,
                    "roi": [[0, 0], [WIDTH, 0], [WIDTH, HEIGHT], [0, HEIGHT]],
                    "gate_line": [[0, 250], [WIDTH, 250]],
                    "arah_masuk": "atas_ke_bawah",
                    "masker": [],
                    "ref_hash": "uji",
                },
            )
        )
        session.commit()
    node = school.node
    school.run_until(at(INSTALL_DAY + timedelta(days=1), "06:58"))
    templates = EncryptedTemplateStore(
        node.database, node.identity.template_key, node.emitter, model_version=MODEL
    )
    for number, siswa_id in enumerate(("sis-0101", "sis-0102", "sis-0103")):
        templates.put(siswa_id, MODEL, np.stack([template(number)] * 3))

    stranger = template(7)
    door = Door(school, [template(0), template(1), stranger])
    lamp = FakeIndicator()
    pipeline = VisionPipeline.from_runtime(
        runtime=node.runtime,
        detector=FakeFaceDetector(callback=door.faces),
        recognizer=FakeRecognizer(backend=door, model_version=MODEL),
        pad=FakePad(score_value=0.95),
        template_store=templates,
        emitter=node.emitter,
        indicator=lamp,
    )
    seen = pipeline.run(door)
    assert (seen.crossings, seen.detected, seen.unmatched) == (3, 2, 1)
    school.run_until(at(INSTALL_DAY + timedelta(days=1), "07:05"))

    guru, sesi_id = school.teacher("guru-01"), "ses-20270111-1"
    assert [row["sesi_id"] for row in guru.ok("GET", "sesi/aktif")] == [sesi_id]
    assert guru.http.get(f"/guru/sesi/{sesi_id}").status_code == 200
    view = guru.ok("GET", f"sesi/{sesi_id}/kehadiran")
    assert view["sesi"]["lencana"] == {"jaringan": "ONLINE", "kamera": "OK"}
    assert (view["ringkasan"]["hadir"], view["ringkasan"]["belum_tercatat"]) == (2, 30)
    present = {row["siswa_id"] for row in view["siswa"] if row["status_hadir"] == "HADIR"}
    assert present == {"sis-0101", "sis-0102"}
    assert node.runtime.active_session(format_timestamp(school.clock.now))["kelas_id"] == KELAS
