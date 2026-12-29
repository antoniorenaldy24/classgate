"""Uji alat ``tools.volunteer_trial`` dengan wajah tiruan; tidak ada gambar orang."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest
from classgate_node.interfaces import FaceBox, Frame
from classgate_node.vision.models import VisionModels
from classgate_node.vision.pipeline import parse_labels_csv
from cryptography.exceptions import InvalidTag

from tools.volunteer_trial import ENTER, LEAVE, Store, TrialError, VolunteerTrial, read_clip
from tools.volunteer_trial.analyze import (
    FACE,
    NO_CROSSING,
    PHOTO,
    UNKNOWN,
    Outcome,
    approaches,
    attacks_csv,
    best_lines,
    clip_outcome,
    evidence,
    labels_csv,
    match_samples,
    movement,
    report,
    run,
    tally,
)

KEY = bytes(range(32))
# Terang gambar wajah membedakan orang; setelah JPEG nilainya tetap.
LEVELS = {"R01": 90, "R02": 200, "R03": 145, "foto": 40}


class Scene:
    """Kotak wajah per waktu, jadi putar ulang memberi deteksi yang sama."""

    def __init__(self) -> None:
        self.faces: dict[str, list[FaceBox]] = {}

    def detect(self, frame: Frame) -> list[FaceBox]:
        return self.faces.get(frame.ts, [])


class Embedder:
    model_version = "tiruan"
    vectors = {90: (1.0, 0.0, 0.0), 200: (0.0, 1.0, 0.0), 145: (0.4, 0.3, 0.87), 40: (1, 0, 0)}

    def embed(self, crops: Sequence[np.ndarray]) -> np.ndarray:
        levels = [min(self.vectors, key=lambda v, c=crop: abs(v - c.mean())) for crop in crops]
        return np.array([self.vectors[level] for level in levels], dtype=np.float32)


class Liveness:
    def score(self, crops: Sequence[np.ndarray]) -> float:
        return 0.1 if np.mean([crop.mean() for crop in crops]) < 65 else 0.95


class Rig:
    def __init__(self, folder: Path) -> None:
        self.scene = Scene()
        self.models = VisionModels(self.scene, Embedder(), Liveness())  # type: ignore[arg-type]
        self.store = Store(folder, KEY)
        self.trial = VolunteerTrial(self.models, self.store)
        self.index, self.now = 0, 0.0
        noise = np.random.default_rng(3).integers(-35, 36, (360, 640, 1), dtype=np.int16)
        self.noise = np.repeat(np.repeat(noise, 2, axis=0), 2, axis=1)

    def step(self, faces: Sequence[tuple[str, int, int]] = (), turn: float = 0.0) -> str:
        self.index += 1
        self.now += 1 / 12
        minutes, seconds = divmod(self.now, 60)
        ts = f"2026-12-29T09:{int(minutes):02d}:{seconds:06.3f}+07:00"
        noise = np.roll(self.noise, self.index * 40, axis=1)
        image = np.full((720, 1280, 1), 128, dtype=np.int16)
        boxes = []
        for look, x, y in faces:
            image[max(0, y - 130) : y + 290, max(0, x - 130) : x + 260] = LEVELS[look]
            points = ((35, 50), (85, 50), (60 + turn * 50, 78), (42, 105), (78, 105))
            places = tuple((x + a, y + b) for a, b in points)
            boxes.append(FaceBox(x, y, 120, 150, 0.95, places))
        self.scene.faces[ts] = boxes
        pixels = np.clip(image + noise, 0, 255).astype(np.uint8)
        frame = Frame(np.repeat(pixels, 3, axis=2), ts, self.index, 0)
        return self.trial.feed(frame, self.now).message

    def person(self, look: str = "", **traits: bool) -> str:
        code = self.store.add_person(signed=True, **{"terdaftar": True, **traits}).kode
        if self.store.people[code].terdaftar:
            self.trial.start_enrollment(code, self.now)
            for turn in (0.0, -0.27, 0.27):
                for _ in range(20):
                    self.step([(look or code, 500, 250)], turn)
        return code

    def walk(
        self,
        code: str,
        *,
        kind: str = ENTER,
        look: str = "",
        variation: str = "jalan biasa",
        partner: str = "",
    ) -> None:
        self.trial.start_passage(kind, code, variation, self.now, partner)
        path = range(80, 560, 20) if kind != LEAVE else range(540, 60, -20)
        for y in path:
            faces = [(look or code, 300 if partner else 500, y)]
            if partner:
                faces.append((partner, 800, y))
            self.step(faces)
        for _ in range(30):
            self.step()
        assert not self.trial.recording


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    return Rig(tmp_path / "sc02")


def test_one_encrypted_clip_per_passage_and_withdrawal(rig: Rig) -> None:
    code = rig.person()
    assert rig.store.enrolled(code), rig.trial.message
    rig.walk(code)
    clip = rig.store.clips[-1]
    assert (clip.jenis, clip.orang, clip.melewati_garis) == (ENTER, ("R01",), True)
    assert "R01 masuk 1/10 tersimpan." in rig.trial.message
    data = rig.store.path(clip).read_bytes()
    assert b"\xff\xd8\xff\xe0\x00\x10JFIF" not in data
    assert len(list(read_clip(rig.store.path(clip), KEY))) == clip.gambar
    with pytest.raises((InvalidTag, ValueError)):
        list(read_clip(rig.store.path(clip), bytes(32)))

    again = Store(rig.store.root, KEY)
    assert again.people == rig.store.people and again.clips == rig.store.clips
    assert again.withdraw(code) == 2
    assert not list((rig.store.root / "klip").iterdir())
    assert not Store(rig.store.root, KEY).people


def test_refuses_what_the_consent_or_the_plan_does_not_allow(rig: Rig) -> None:
    with pytest.raises(TrialError, match="ditandatangani"):
        rig.store.add_person(signed=False, terdaftar=True)
    known = rig.store.add_person(signed=True, terdaftar=True).kode
    stranger = rig.store.add_person(signed=True, terdaftar=False).kode
    with pytest.raises(TrialError, match="Daftarkan wajah"):
        rig.trial.start_passage(ENTER, known, "jalan biasa", 0.0)
    with pytest.raises(TrialError, match="sengaja tidak"):
        rig.trial.start_enrollment(stranger, 0.0)
    with pytest.raises(TrialError, match="anggota tim"):
        rig.trial.start_passage("foto cetak", stranger, "jalan biasa", 0.0)
    with pytest.raises(TrialError, match="relawan kedua"):
        rig.trial.start_passage(ENTER, stranger, "berdua", 0.0, stranger)
    rig.trial.start_enrollment(known, rig.now)
    rig.step([("R01", 500, 250)])
    rig.trial.stop()
    assert not rig.store.clips and not list((rig.store.root / "klip").iterdir())


def test_camera_dropout_discards_the_clip(rig: Rig) -> None:
    code = rig.person(terdaftar=False)
    rig.trial.start_passage(ENTER, code, "jalan biasa", rig.now)
    for y in range(80, 200, 20):
        rig.step([("R03", 500, y)])
    rig.now += 1.5
    assert "terputus" in rig.step([("R03", 500, 200)])
    assert not rig.trial.recording and not rig.store.clips
    assert not list((rig.store.root / "klip").iterdir())


def test_clock_moving_back_discards_the_clip(rig: Rig) -> None:
    code = rig.person(terdaftar=False)
    rig.now = 10.0
    rig.trial.start_passage(ENTER, code, "jalan biasa", rig.now)
    rig.step([("R03", 500, 80)])
    image = np.zeros((720, 1280, 3), dtype=np.uint8)
    earlier = Frame(image, "2026-12-29T08:59:59.000+07:00", rig.index + 1, 0)
    assert "Jam komputer" in rig.trial.feed(earlier, rig.now + 0.1).message
    assert not rig.trial.recording and not rig.store.clips


def test_report_measures_right_wrong_and_fake(rig: Rig) -> None:
    first = rig.person(tim=True, boleh_tampil=True)
    second = rig.person(kacamata=True)
    stranger = rig.person(terdaftar=False)
    for code in (first, second, stranger):
        rig.walk(code)
        rig.walk(code, kind=LEAVE)
    rig.walk(first, variation="berdua", partner=second)
    rig.walk(first, kind="foto cetak", look="foto")
    # Label operator menang: wajah R02 yang dilabeli R01 harus terhitung tertukar.
    rig.walk(first, look="R02")

    data = run(rig.store, rig.models, {"pembanding": Embedder()})  # type: ignore[dict-item]
    results = [clip_outcome(result, "sface") for result in data.results]
    assert (results[0].result, results[0].person) == (FACE, first)
    assert results[1].result != FACE  # keluar
    assert (results[2].result, results[2].person) == (FACE, second)
    assert results[4].result == UNKNOWN
    assert results[7].result == PHOTO
    pair = {
        track.final and max(track.final.scores["sface"].items(), key=lambda i: i[1])[0]
        for track in data.results[6].tracks
    }
    assert pair == {first, second}
    assert tally(data, "sface") == {
        "terdaftar": 3,
        "benar": 2,
        "salah_orang": 1,
        "gagal": 0,
        "tak_terdaftar": 1,
        "asing_dikenali": 0,
    }
    # Ambang yang terlalu rendah menerima orang tak terdaftar (skor 0,4).
    assert tally(data, "sface", tau_match=0.36)["asing_dikenali"] == 1
    assert {sample.source for sample in match_samples(data, "sface")} == {first, second, stranger}

    text, summary = report(data, machine="uji", today="2026-12-29")
    assert "Internal, bukan lapangan" in text and "Relawan 3 dari target 15." in text
    assert "relawan berkacamata" in text and "foto cetak | 1 | 0/1" in text
    assert set(summary["model"]) == {"sface", "pembanding"}

    labels = parse_labels_csv(labels_csv(data))
    assert len(labels) == 9 and {label.identitas for label in labels} == {"R01", "R02", "R03"}
    assert attacks_csv(data).splitlines()[1].endswith(f"{first},foto_cetak,")


def test_report_works_for_the_first_try_with_one_person(rig: Rig) -> None:
    rig.walk(rig.person())
    text, summary = report(run(rig.store, rig.models, {}), machine="uji", today="2026-12-29")
    assert summary["model"]["sface"]["ambang_sekarang"]["benar"] == 1
    assert "Relawan 1 dari target 15." in text and "Belum ada orang tidak terdaftar." in text


def test_report_finds_a_better_line_from_the_same_clips(rig: Rig) -> None:
    code = rig.person()
    rig.trial.set_line(0.9, "turun")
    rig.walk(code)
    rig.walk(code, kind=LEAVE)
    assert "tidak melewati garis" not in rig.trial.message
    data = run(rig.store, rig.models, {})  # type: ignore[arg-type]
    entry, exit_ = data.results
    assert clip_outcome(entry, "sface").result == NO_CROSSING
    assert (movement(entry), movement(exit_)) == ("turun", "naik")
    assert not approaches(entry)
    direction, fraction, right, wrong = best_lines(data)[0]
    assert (direction, right, wrong) == ("turun", 1, 0)
    text, summary = report(data, machine="uji", today="2026-12-29")
    assert "| 2026-12-29 | turun | 90% | 0/1 (0,0%) |" in text
    assert summary["garis"]["tanpa_garis"]["0.65"][:2] == [1, 1]

    moved = run(rig.store, rig.models, {}, line=(fraction, direction))
    assert clip_outcome(moved.results[0], "sface") == Outcome(FACE, code)


def test_evidence_blurs_unless_allowed(rig: Rig, tmp_path: Path) -> None:
    import cv2

    for allowed in (True, False):
        rig.walk(rig.person(boleh_tampil=allowed))
    spread = {}
    for path in evidence(rig.store, rig.models, rig.store.root / "bukti"):
        image = cv2.imread(str(path))
        spread[path.stem] = float(image[130:180, 535:585].std())
    assert spread["R01"] > 10 > spread["R02"]
    rig.store.withdraw("R01")
    assert not (rig.store.root / "bukti" / "R01.jpg").exists()


def test_command_refuses_a_folder_inside_the_repo(capsys: pytest.CaptureFixture[str]) -> None:
    pytest.importorskip("tkinter", exc_type=ImportError)
    from tools.volunteer_trial.__main__ import main

    assert main(["laporan", "--data", "var/uji-relawan"]) == 2
    assert "di luar repo" in capsys.readouterr().err
    assert not Path("var/uji-relawan").exists()


def test_command_explains_a_refused_folder(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    pytest.importorskip("tkinter", exc_type=ImportError)
    import tools.volunteer_trial.__main__ as command

    def refuse(path: Path) -> bytes:
        raise PermissionError(5, "ditolak")

    monkeypatch.setattr(command, "load_or_create_key", refuse)
    assert command.main(["--data", "~/uji-ditolak", "--key-file", "~/uji-ditolak/kunci"]) == 2
    assert "Folder rekaman ditolak" in capsys.readouterr().err


def test_window_adds_a_volunteer_and_shows_progress(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    tk = pytest.importorskip("tkinter", exc_type=ImportError)
    import tools.volunteer_trial.__main__ as command
    from tools.face_trial.__main__ import draw

    said: list[str] = []
    for name in ("showinfo", "showerror", "showwarning"):
        monkeypatch.setattr(command.messagebox, name, lambda _, text, **__: said.append(text))
    monkeypatch.setattr(command, "beep", lambda *_: None)
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("tidak ada layar")
    root.withdraw()

    class Source:
        def close(self) -> None:
            return None

    camera = command.Camera(Source(), rig.trial)  # type: ignore[arg-type]
    window = command.Window(root, camera, rig.trial)
    window._add_person()
    assert "ditandatangani" in said[-1] and not rig.store.people
    window.signed.set(True)
    window.traits["terdaftar"].set(False)
    window._add_person()
    assert "R01" in said[-1] and window.person.get() == "R01"
    window._toggle()
    camera.actions.get()()
    assert rig.trial.recording
    rig.step([("R03", 500, 200)])
    frame = Frame(np.zeros((720, 1280, 3), dtype=np.uint8), "2026-12-29T10:00:00+07:00", 9, 0)
    sight = rig.trial.feed(frame, rig.now)
    camera.views.put((draw(frame.image, sight, rig.trial), sight))  # type: ignore[arg-type]
    window.refresh()
    assert window.toggle.cget("text") == "Selesai (Spasi)"
    window._toggle()
    camera.actions.get()()
    window.refresh()
    window.signed.set(True)
    window.traits["tim"].set(True)
    window._update_consent()
    assert "bagian B ya, C tidak" in said[-1] and rig.store.people["R01"].tim
    window._update_consent()
    assert "ditandatangani" in said[-1] and Store(rig.store.root, KEY).people["R01"].tim
    row = window.table.item(window.table.get_children()[0], "values")
    assert row[:3] == ("R01", "tidak", "1/10")
    root.update_idletasks()
    print("ukuran jendela", root.winfo_reqwidth(), root.winfo_reqheight())
    root.destroy()
