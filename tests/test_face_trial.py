"""Uji alat ``tools.face_trial`` dengan model tiruan dan gambar sintetis."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from classgate_node.interfaces import FaceBox, Frame
from classgate_node.vision.models import VisionModels

from tools.face_trial import (
    FRAME_COLUMNS,
    PERSON,
    TRY_COLUMNS,
    FaceTrial,
    Record,
    record_line,
    summarize,
)


class Scene:
    """Satu wajah tiruan yang letak dan arahnya diatur uji."""

    def __init__(self) -> None:
        self.index = 0
        self.position: tuple[float, float] | None = None
        self.turn = 0.0
        self.second: tuple[float, float] | None = None

    def detect(self, frame: Frame) -> list[FaceBox]:
        nose = 60 + self.turn * 50
        points = ((35, 50), (85, 50), (nose, 78), (42, 105), (78, 105))
        return [
            FaceBox(x, y, 120, 150, 0.95, tuple((x + a, y + b) for a, b in points))
            for x, y in filter(None, (self.position, self.second))
        ]


class Embedder:
    model_version = "tiruan"

    def __init__(self) -> None:
        self.vector = np.array([1.0, 0.0], dtype=np.float32)
        self.bright = np.array([0.0, 1.0], dtype=np.float32)

    def embed(self, crops: Sequence[np.ndarray]) -> np.ndarray:
        # Wajah kedua digambar lebih terang, jadi vektornya bisa dibedakan.
        return np.stack([self.bright if crop.mean() > 170 else self.vector for crop in crops])


class Liveness:
    value = 0.9

    def score(self, crops: Sequence[np.ndarray]) -> float:
        return self.value


class Rig:
    def __init__(self, **options: Any) -> None:
        self.scene, self.embedder, self.liveness = Scene(), Embedder(), Liveness()
        self.now = 0.0
        self.full = False
        self.image = np.random.default_rng(5).integers(0, 255, (720, 1280, 3), dtype=np.uint8)
        self.records: list[Record] = []
        self.frames: list[str] = []
        self.trial = FaceTrial(
            VisionModels(self.scene, self.embedder, self.liveness),  # type: ignore[arg-type]
            on_record=self.records.append,
            on_frame=self.frames.append,
            **options,
        )

    def step(self, count: int = 1) -> str:
        message = ""
        for _ in range(count):
            self.scene.index += 1
            self.now += 1 / 12
            minutes, seconds = divmod(self.now, 60)
            ts = f"2026-12-28T09:{int(minutes):02d}:{seconds:06.3f}+07:00"
            # MotionGate melewati gambar diam, jadi isinya digeser tiap frame.
            image = np.roll(self.image, self.scene.index * 40, axis=1)
            if self.scene.second is not None:
                x, y = (int(value) for value in self.scene.second)
                patch = image[max(0, y - 100) : y + 260, max(0, x - 100) : x + 230]
                patch[:] = 155 + patch // 3
            full = np.repeat(np.repeat(image, 2, axis=0), 2, axis=1) if self.full else None
            frame = Frame(image, ts, self.scene.index, 0, full=full)
            message = self.trial.feed(frame, self.now).message
        return message

    def enroll(self) -> None:
        self.scene.position = (500, 250)
        for turn in (0.0, -0.27, 0.27):
            self.scene.turn = turn
            self.step(20)  # sepuluh gambar per pose, berjarak 0,15 detik
        self.scene.turn, self.scene.position = 0.0, None
        self.step(20)

    def walk(self, start: int = 80, stop: int = 560) -> None:
        for y in range(start, stop, 20):
            self.scene.position = (500, y)
            self.step()
        self.scene.position = None
        self.step(50)


@pytest.fixture
def rig() -> Rig:
    return Rig()


def test_enrolls_three_poses_then_recognizes_a_passage(rig: Rig) -> None:
    assert "Wajah belum terlihat" in rig.step()
    rig.enroll()
    assert not rig.trial.enrolling
    assert rig.trial.templates.vectors[PERSON].shape == (3, 2)
    rig.walk()
    passage = rig.records[-1]
    assert (passage["jenis"], passage["hasil"]) == ("lintasan", "DIKENALI")
    assert passage["skor_kenal"] == pytest.approx(1.0)
    assert passage["frame_layak"] >= 5 and passage["skor_asli"] == pytest.approx(0.9)


def test_other_person_photo_and_stopping_short(rig: Rig) -> None:
    rig.enroll()
    rig.trial.set_label("orang lain")
    rig.embedder.vector = np.array([0.2, 0.98], dtype=np.float32)
    rig.walk()
    rig.trial.set_label("foto cetak")
    rig.liveness.value = 0.1
    rig.walk()
    rig.walk(stop=240)
    assert [item["hasil"] for item in rig.records[-3:]] == [
        "TIDAK DIKENALI",
        "DITOLAK SEBAGAI FOTO",
        "-",
    ]
    text = "\n".join(summarize(rig.records))
    assert "orang lain: 1 lintasan; tidak dikenali 1; skor kenal 0.20-0.20" in text
    assert "tidak melewati garis: 1" in text


def test_photo_cannot_enroll_unless_the_check_is_switched_off(rig: Rig) -> None:
    rig.liveness.value = 0.2
    rig.scene.position = (500, 250)
    assert "Dikira foto" in rig.step(5)
    rig.enroll()
    assert rig.trial.enrolling and not rig.trial.templates.vectors
    rig.trial.enroll_check_pad = False
    rig.trial.start_enrollment()
    rig.enroll()
    assert not rig.trial.enrolling
    rig.trial.start_enrollment()
    assert not rig.trial.templates.vectors  # daftar ulang menghapus wajah lama


def test_distance_measurement_is_guided_by_sound(rig: Rig) -> None:
    """Tanpa melihat layar: diam saat bunyi panjang, pindah saat dua bunyi pendek."""

    cues: list[str] = []
    rig.trial.on_cue = cues.append
    rig.scene.position = (500, 250)
    rig.trial.start_distances(rig.now)
    assert "1 m" in rig.step()
    rig.step(12 * 60)
    assert cues == ["mulai", "pindah"] * 3 + ["mulai", "selesai"]
    rows = [item for item in rig.records if item["jenis"] == "jarak"]
    assert [item["jarak_m"] for item in rows] == [1.0, 1.5, 2.0, 3.0]
    assert all(item["lebar_wajah_px"] == 120 and item["persen_layak"] == 100 for item in rows)
    assert "skor_kenal" not in rows[0]  # belum ada wajah terdaftar
    assert rig.trial.enrolling  # pendaftaran dilanjutkan setelah pengukuran
    # Median 1,75 m x 120 px / 80 px.
    assert summarize(rig.records)[-1].endswith("80 px: 2.6 m")


def test_distance_scores_compare_original_and_small_image(rig: Rig) -> None:
    rig.enroll()
    rig.full = True
    rig.scene.position = (500, 250)
    rig.trial.start_distances(rig.now)
    rig.step(12 * 18)
    row = rig.records[-1]
    assert row["lebar_wajah_px"] == 240  # dua kali gambar kecil
    for name, value in {"skor_kenal": 1.0, "skor_asli": 0.9}.items():
        assert row[name] == row[name + "_720p"] == pytest.approx(value)
    assert "kenal 1.00, kenal 720p 1.00" in summarize(rig.records)[-2]


def test_unclear_passage_names_its_own_cause(rig: Rig) -> None:
    """Berdiri lama dengan wajah jelas tidak boleh menutupi sebab lintasan gagal."""

    rig.enroll()
    rig.scene.position = (500, 60)
    rig.step(10)
    rig.scene.position = None
    rig.step(14)  # lintasan pelacak berakhir, tetapi orangnya belum pergi
    rig.scene.turn = 1.2
    rig.walk()
    failed = rig.records[-1]
    assert failed["hasil"] == "WAJAH KURANG JELAS"
    assert failed["sebab"] == "terlalu menoleh"
    assert failed["frame_layak"] == 0 and failed["lintasan_terputus"] == 1


def test_live_recognition_needs_no_line_and_repeats_by_itself(rig: Rig) -> None:
    rig.trial.set_live(True)
    rig.enroll()
    rig.records.clear()
    rig.scene.position = (300, 100)
    rig.step(3)
    for x in range(300, 700, 40):  # berjalan menyamping, tidak melewati garis apa pun
        rig.scene.position = (x, 100)
        message = rig.step()
    assert message.startswith("Orang 1 DIKENALI dalam 0.")
    assert "Ulang dalam" in rig.step(20)
    assert len(rig.records) == 1  # jeda: belum ada percobaan baru
    rig.step(30)  # tetap berdiri, tanpa menutup wajah atau kamera
    values = rig.frames[-1].split(",")
    assert len(values) == len(FRAME_COLUMNS.split(",")) == 13  # angka saja, tanpa vektor
    assert values[1:3] == ["biasa", "1"] and float(values[-3]) == pytest.approx(1.0)
    assert values[-1] == PERSON
    assert [item["hasil"] for item in rig.records] == ["DIKENALI"] * 2
    row = rig.records[0]
    assert (row["jenis"], row["hasil"]) == ("langsung", "DIKENALI")
    assert 0 < row["detik_sejak_jelas"] <= 0.5 and row["skor_kenal"] == pytest.approx(1.0)
    rig.scene.position = None
    rig.step(15)
    rig.trial.set_label("orang lain")
    rig.embedder.vector = np.array([0.2, 0.98], dtype=np.float32)
    rig.scene.position = (300, 100)
    assert "skor 0.20, perlu 0.65" in rig.step(20)
    before = len(rig.records)
    assert rig.step(45).startswith("Tidak dikenali (skor 0.20). Ulang dalam")  # batas 5 detik
    rig.scene.position = None
    rig.step(15)
    assert len(rig.records) == before + 1  # pergi saat jeda tidak dihitung lagi
    assert (rig.records[-1]["hasil"], rig.records[-1]["skor_kenal"]) == ("TIDAK DIKENALI", 0.2)
    text = "\n".join(summarize(rig.records))
    assert "uji langsung biasa: dikenali 2 dari 2, median 0." in text
    assert "uji langsung orang lain: dikenali 0 dari 1; skor 0.20-0.20" in text


def test_compared_models_score_the_same_faces_without_changing_the_result() -> None:
    other = Embedder()
    tries: list[str] = []
    rig = Rig(compare={"lain": other}, on_try=tries.append)
    rig.trial.set_live(True)
    rig.enroll()
    assert rig.trial.others["lain"].vectors[PERSON].shape == (3, 2)
    rig.records.clear()
    other.vector = np.array([0.6, 0.8], dtype=np.float32)
    rig.scene.position = (300, 100)
    rig.step(20)
    rig.scene.position = None
    rig.step(15)
    assert [item["jenis"] for item in rig.records] == ["langsung", "perbandingan"]
    assert rig.records[0]["hasil"] == "DIKENALI"
    assert rig.records[1]["skor"] == {"sface": 1.0, "lain": 0.6}
    rows = [line.split(",") for line in tries]
    assert all(len(row) == len(TRY_COLUMNS.split(",")) for row in rows)
    # Penilaian berlanjut setelah model utama berhasil, sama banyak untuk tiap model.
    assert [row[2] for row in rows].count("lain") == len(rows) / 2 >= 2
    assert "model lain: biasa 0.60-0.60 (median 0.60, n=1)" in summarize(rig.records)


def test_live_test_rejects_a_photo_and_names_an_unclear_face(rig: Rig) -> None:
    rig.trial.set_live(True)
    rig.enroll()
    rig.liveness.value = 0.1
    for turn in (0.0, 1.2):
        rig.scene.turn, rig.scene.position = turn, (400, 200)
        rig.step(12)
        rig.scene.position = None
        rig.step(15)
    photo, turned = rig.records[-2:]
    assert photo["hasil"] == "DITOLAK SEBAGAI FOTO"
    assert (turned["hasil"], turned["sebab"]) == ("WAJAH KURANG JELAS", "terlalu menoleh")


def test_nothing_is_written_and_log_lines_hold_numbers_only(
    rig: Rig, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """INV-01: tidak ada citra atau vektor yang keluar dari RAM."""

    monkeypatch.chdir(tmp_path)
    rig.enroll()
    rig.walk()
    assert list(tmp_path.iterdir()) == []
    assert all(len(record_line(item)) < 600 for item in rig.records)
    with pytest.raises(ValueError, match="angka"):
        record_line({"gambar": "x" * 2000})


def enroll_two(rig: Rig) -> None:
    rig.enroll()
    embedders = [rig.embedder, *rig.trial.compare.values()]
    first = [item.vector for item in embedders]
    for item in embedders:
        item.vector = item.bright
    rig.trial.start_enrollment(add=True)
    rig.enroll()
    for item, vector in zip(embedders, first, strict=True):
        item.vector = vector
    rig.records.clear()


def test_adding_a_person_keeps_the_first_and_restarting_clears_all(rig: Rig) -> None:
    enroll_two(rig)
    assert set(rig.trial.templates.vectors) == {"R01", "R02"}
    rig.trial.start_enrollment()
    assert rig.trial.templates.vectors == {}


def test_two_people_in_one_picture_are_each_recognized() -> None:
    rig = Rig(compare={"lain": Embedder()})
    rig.trial.set_live(True)
    enroll_two(rig)
    rig.scene.position, rig.scene.second = (200, 250), (800, 250)
    message = rig.step(14)
    assert "2 wajah" in message and "Orang 1" in message and "Orang 2" in message
    rig.scene.position = rig.scene.second = None
    rig.step(15)
    live = [item for item in rig.records if item["jenis"] == "langsung"]
    assert sorted((item["hasil"], item["orang"]) for item in live) == [
        ("DIKENALI", "Orang 1"),
        ("DIKENALI", "Orang 2"),
    ]
    assert all(item["skor_orang_lain"] == 0.0 for item in live)
    assert "model lain: skor ke orang terdaftar lain 0.00-0.00" in "\n".join(summarize(rig.records))


def test_a_stranger_beside_a_registered_person_stays_unknown() -> None:
    rig = Rig()
    rig.trial.set_live(True)
    rig.enroll()
    rig.records.clear()
    rig.scene.position, rig.scene.second = (200, 250), (800, 250)
    rig.step(75)
    results = {item.get("orang", "-"): item["hasil"] for item in rig.records}
    assert results == {"Orang 1": "DIKENALI", "-": "TIDAK DIKENALI"}


def test_faces_too_alike_are_not_given_a_name() -> None:
    rig = Rig()
    rig.trial.set_live(True)
    rig.embedder.bright = np.array([0.999, 0.04], dtype=np.float32)
    enroll_two(rig)
    rig.scene.position = (200, 250)
    rig.step(75)
    assert {item["hasil"] for item in rig.records} == {"TIDAK DIKENALI"}


def test_weak_front_pose_is_announced_and_repeated() -> None:
    """Acuan depan yang tidak cocok dengan kedua sisi direkam ulang, bukan disimpan."""

    rig = Rig()
    side = rig.embedder.vector
    rig.embedder.vector = np.array([0.5, 0.866], dtype=np.float32)
    rig.scene.position = (500, 250)
    rig.step(20)
    rig.embedder.vector = side
    for turn in (-0.27, 0.27):
        rig.scene.turn = turn
        message = rig.step(20)
    assert rig.records[-1]["hasil"] == "ULANGI depan" and rig.trial.enrolling
    assert "ulangi: lihat lurus ke kamera" in message
    rig.scene.turn = 0.0
    rig.step(20)
    done = rig.records[-1]
    assert done["hasil"] == "SELESAI" and done["diulang"] == {"sface": 1}
    assert done["pose_lemah"] == [] and done["kemiripan_acuan"]["depan_kiri"] == 1.0
    record_line(done)
