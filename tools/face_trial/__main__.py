"""Jendela uji wajah: ``python -m tools.face_trial`` (lihat README.md)."""

from __future__ import annotations

import argparse
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tkinter import messagebox, ttk

import cv2
import numpy as np
from classgate_common.timeutil import now_wib
from classgate_node.interfaces import Recognizer
from classgate_node.vision.models import ModelsUnavailable, load_models
from classgate_node.vision.recognize import create_recognizer
from classgate_node.vision.source import OpenCVFrameSource

from tools.models import DEFAULT_MANIFEST, load_manifest, sha256_file

from . import (
    DIRECTIONS,
    FRAME_COLUMNS,
    LABELS,
    MAX_PEOPLE,
    TRY_COLUMNS,
    FaceTrial,
    Record,
    Sight,
    record_line,
    summarize,
    write_log,
)

VIEW = (960, 540)
DARK, GOOD, BAD = "#101418", "#7ee2a8", "#ffb4a9"
CONSENT = (
    "Uji ini memakai wajah Anda.\n\n"
    "• Hanya untuk orang dewasa yang setuju, bukan siswa.\n"
    "• Gambar dan data wajah hanya ada di memori, hilang saat jendela ditutup.\n"
    "• Yang disimpan hanya angka: skor, lebar wajah, dan hasil.\n"
    "• Orang lain yang ikut tampil juga harus setuju lebih dulu."
)


def beep(*tones: tuple[int, int]) -> None:
    """Bunyi singkat supaya hasil terdengar tanpa melihat layar (Windows dan macOS)."""

    if sys.platform == "darwin":
        name = "Basso" if tones[0][0] < 500 else "Glass" if len(tones) > 1 else "Tink"
        subprocess.Popen(["/usr/bin/afplay", f"/System/Library/Sounds/{name}.aiff"])
        return
    if sys.platform != "win32":
        return
    import winsound

    threading.Thread(
        target=lambda: [winsound.Beep(hz, ms) for hz, ms in tones], daemon=True
    ).start()


CUES: dict[str, tuple[tuple[int, int], ...]] = {
    "mulai": ((1000, 800),),
    "pindah": ((700, 150), (700, 150)),
    "selesai": ((900, 150), (1200, 150), (1500, 300)),
}


def draw(image: np.ndarray, sight: Sight, trial: FaceTrial) -> bytes:
    """Gambar kotak dan garis pintu, lalu kembalikan PPM di RAM."""

    scale = VIEW[0] / image.shape[1]
    view = cv2.resize(image, VIEW)
    tags = sight.tags or [(box, "", False) for box in sight.boxes]
    for box, text, recognized in tags:
        good = recognized or (sight.quality is not None and sight.quality.eligible)
        corner = (int(box.x * scale), int(box.y * scale))
        end = (int((box.x + box.w) * scale), int((box.y + box.h) * scale))
        cv2.rectangle(view, corner, end, (90, 220, 90) if good else (60, 140, 255), 2)
        if text:
            place = (corner[0], max(18, corner[1] - 8))
            for color, width in (((0, 0, 0), 4), ((255, 255, 255), 1)):
                cv2.putText(view, text, place, cv2.FONT_HERSHEY_SIMPLEX, 0.6, color, width)
    if not trial.enrolling and not trial.live:
        first, second = trial.gate_line()
        cv2.line(
            view,
            (int(first[0] * scale), int(first[1] * scale)),
            (int(second[0] * scale), int(second[1] * scale)),
            (255, 200, 0),
            2,
        )
    rgb = cv2.cvtColor(view, cv2.COLOR_BGR2RGB)
    return b"P6 %d %d 255 " % VIEW + rgb.tobytes()


class Camera(threading.Thread):
    """Baca kamera dan jalankan uji di luar thread jendela."""

    def __init__(self, source: OpenCVFrameSource, trial: FaceTrial) -> None:
        super().__init__(daemon=True)
        self.source, self.trial = source, trial
        self.views: queue.Queue[tuple[bytes, Sight]] = queue.Queue(maxsize=1)
        self.actions: queue.Queue[Callable[[], None]] = queue.Queue()
        self.error: str | None = None

    def run(self) -> None:
        try:
            for frame in self.source.frames():
                while not self.actions.empty():
                    self.actions.get()()
                sight = self.trial.feed(frame, time.monotonic())
                if self.views.empty():
                    self.views.put((draw(frame.image, sight, self.trial), sight))
        except Exception as exc:  # ditampilkan di jendela; tanpa URL kamera
            self.error = type(exc).__name__


class Window:
    def __init__(self, root: tk.Tk, camera: Camera, log: Path) -> None:
        self.root, self.camera, self.trial, self.log = root, camera, camera.trial, log
        self.results: queue.Queue[Record] = queue.Queue()
        self.trial.on_record = self.results.put
        self.frames: queue.Queue[str] = queue.Queue()
        self.trial.on_frame = self.frames.put
        self.frame_log = log.with_name(log.stem + "-gambar.csv")
        self.tries: queue.Queue[str] = queue.Queue()
        self.trial.on_try = self.tries.put
        self.try_log = log.with_name(log.stem + "-model.csv")
        self.trial.on_cue = lambda cue: beep(*CUES[cue])
        self.last_view = time.monotonic()
        self.photo: tk.PhotoImage | None = None
        root.title("ClassGate — uji wajah satu orang")
        root.configure(bg=DARK)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.message = tk.Label(
            root, text="Menunggu gambar kamera...", bg=DARK, fg="white", font=("Segoe UI", 20)
        )
        self.message.pack(fill="x", pady=(10, 4))
        self.canvas = tk.Label(root, bg="black", width=VIEW[0], height=VIEW[1])
        self.canvas.configure(image=self._blank())
        self.canvas.pack(padx=12)
        self.detail = tk.Label(root, bg=DARK, fg="#c8d0d8", font=("Segoe UI", 11))
        self.detail.pack(fill="x", pady=4)
        self._controls()
        self.history = tk.Listbox(root, height=6, font=("Consolas", 11), bg="#1a2026", fg="white")
        self.history.pack(fill="both", expand=True, padx=12, pady=(4, 12))
        root.after(50, self.refresh)

    def _blank(self) -> tk.PhotoImage:
        self.photo = tk.PhotoImage(width=VIEW[0], height=VIEW[1])
        return self.photo

    def _controls(self) -> None:
        bar = ttk.Frame(self.root, padding=6)
        bar.pack(fill="x", padx=12)
        self.label = tk.StringVar(value=self.trial.label)
        self.direction = tk.StringVar(value=self.trial.direction)
        self.line = tk.IntVar(value=round(self.trial.line_fraction * 100))
        self.check_pad = tk.BooleanVar(value=True)

        def put(widget: tk.Widget) -> None:
            widget.pack(side="left", padx=4)

        put(ttk.Label(bar, text="Lintasan berikutnya:"))
        label = ttk.Combobox(
            bar, textvariable=self.label, values=LABELS, state="readonly", width=12
        )
        label.bind("<<ComboboxSelected>>", lambda _: self._set_label())
        put(label)
        put(ttk.Label(bar, text="Wajah bergerak:"))
        direction = ttk.Combobox(
            bar, textvariable=self.direction, values=tuple(DIRECTIONS), state="readonly", width=9
        )
        direction.bind("<<ComboboxSelected>>", lambda _: self._set_line())
        put(direction)
        put(ttk.Label(bar, text="Garis (%):"))
        put(
            ttk.Spinbox(
                bar,
                from_=10,
                to=90,
                increment=5,
                width=4,
                textvariable=self.line,
                command=self._set_line,
            )
        )
        put(ttk.Button(bar, text="Uji pengenalan", command=lambda: self._set_live(True)))
        put(ttk.Button(bar, text="Uji garis pintu", command=lambda: self._set_live(False)))
        put(ttk.Button(bar, text="Daftar ulang", command=self._enroll_again))
        put(ttk.Button(bar, text="Tambah orang", command=self._add_person))
        put(ttk.Button(bar, text="Ukur jarak", command=self._distances))
        put(
            ttk.Checkbutton(
                bar,
                text="Tolak foto saat mendaftar",
                variable=self.check_pad,
                command=self._enroll_again,
            )
        )

    def _set_label(self) -> None:
        value = self.label.get()
        self.camera.actions.put(lambda: self.trial.set_label(value))

    def _set_live(self, live: bool) -> None:
        self.camera.actions.put(lambda: self.trial.set_live(live))

    def _set_line(self) -> None:
        fraction, direction = self.line.get() / 100, self.direction.get()
        self.camera.actions.put(lambda: self.trial.set_line(fraction=fraction, direction=direction))

    def _enroll_again(self) -> None:
        check = self.check_pad.get()

        def restart() -> None:
            self.trial.enroll_check_pad = check
            self.trial.start_enrollment()

        self.camera.actions.put(restart)

    def _add_person(self) -> None:
        """Orang berikutnya menyetujui sendiri; yang sudah terdaftar tetap tersimpan."""

        if len(self.trial.templates.vectors) >= MAX_PEOPLE:
            messagebox.showinfo("ClassGate", f"Paling banyak {MAX_PEOPLE} orang.", parent=self.root)
        elif messagebox.askyesno("ClassGate — persetujuan", CONSENT, parent=self.root):
            self.camera.actions.put(lambda: self.trial.start_enrollment(add=True))

    def _distances(self) -> None:
        self.camera.actions.put(lambda: self.trial.start_distances(time.monotonic()))

    def refresh(self) -> None:
        while not self.results.empty():
            self._show_record(self.results.get())
        self._write_frames()
        try:
            data, sight = self.camera.views.get_nowait()
        except queue.Empty:
            if self.camera.error is not None:
                self.message.configure(text=f"Uji berhenti: {self.camera.error}", fg=BAD)
            elif time.monotonic() - self.last_view > 8:
                self.message.configure(text="Belum ada gambar dari kamera.", fg=BAD)
        else:
            self.last_view = time.monotonic()
            self.photo = tk.PhotoImage(data=data)
            self.canvas.configure(image=self.photo)
            self._show_sight(sight)
        self.root.after(50, self.refresh)

    def _show_sight(self, sight: Sight) -> None:
        if sight.message:
            self.message.configure(text=sight.message, fg=GOOD if sight.good else "white")
        parts = [f"wajah terlihat: {len(sight.boxes)}"]
        if sight.quality is not None:
            parts.append(f"lebar {sight.quality.width_px:.0f} px (minimal 80)")
            if sight.quality.yaw_deg is not None and sight.quality.pitch_deg is not None:
                parts.append(f"menoleh {sight.quality.yaw_deg:+.0f}°")
                parts.append(f"menunduk {sight.quality.pitch_deg:+.0f}°")
        if sight.pad is not None:
            parts.append(f"skor asli {sight.pad:.2f}")
        self.detail.configure(text="   |   ".join(parts))

    def _show_record(self, record: Record) -> None:
        self._write(f"{now_wib():%H:%M:%S} {record_line(record)}")
        result = str(record["hasil"])
        if record["jenis"] == "pendaftaran":
            beep((1000, 120)) if result != "SELESAI" else beep((900, 120), (1200, 120), (1500, 250))
            text = f"pendaftaran {record.get('orang', '')}: {result.lower()}"
        elif record["jenis"] == "perbandingan":
            text = f"{record['label']}: skor per model " + "  ".join(
                f"{name}={value:.2f}" for name, value in record["skor"].items()
            )
            if "skor_orang_lain" in record:
                text += "  ke orang lain " + "/".join(
                    f"{value:.2f}" for value in record["skor_orang_lain"].values()
                )
        elif record["jenis"] == "jarak":
            text = (
                f"jarak {result}: lebar {record['lebar_wajah_px']} px, "
                f"layak {record['persen_layak']}%, kenal={record.get('skor_kenal')}"
            )
        else:
            good = result == "DIKENALI"
            if record["jenis"] in ("lintasan", "langsung"):
                beep((1400, 300)) if good else beep((400, 200), (400, 200))
                self.message.configure(text=result, fg=GOOD if good else BAD)
            cause = f" ({record['sebab']})" if record.get("sebab") else ""
            text = (
                f"{record['label']}: {result if result != '-' else record['jenis']}{cause}"
                f"  {record.get('orang', '')}  kenal={record.get('skor_kenal')}"
                f"  asli={record.get('skor_asli')}"
                f"  detik={record.get('detik_sejak_jelas')}"
                f"  frame layak={record['frame_layak']}  lebar={record['lebar_wajah_px']}"
            )
        self.history.insert(0, f"{now_wib():%H:%M:%S}  {text}")

    def close(self) -> None:
        self.camera.source.close()
        if self.trial.background is not None:
            # Percobaan terakhir masih dihitung; tunggu supaya angkanya ikut tercatat.
            self.camera.join(3)
            self.trial.background.shutdown(wait=True)
        while not self.results.empty():
            self._show_record(self.results.get())
        self._write_frames()
        lines = summarize(self.trial.records)
        for line in lines:
            self._write("RINGKASAN " + line)
        self._write("Label: internal, bukan lapangan. Verifikasi manusia: belum")
        self.root.destroy()
        print("\n".join(lines))
        print(f"Catatan (tanpa gambar): {self.log}")

    def _write_frames(self) -> None:
        self._write_rows(self.frames, self.frame_log, FRAME_COLUMNS)
        self._write_rows(self.tries, self.try_log, TRY_COLUMNS)

    def _write_rows(self, rows: queue.Queue[str], path: Path, header: str) -> None:
        lines = [rows.get() for _ in range(rows.qsize())]
        if not lines:
            return
        if not path.exists():
            lines.insert(0, header)
        try:
            write_log(path, "\n".join(lines))
        except OSError as exc:
            print(f"Angka per gambar gagal ditulis ({type(exc).__name__})", file=sys.stderr)

    def _write(self, line: str) -> None:
        """Catatan yang gagal ditulis tidak boleh menahan jendela tetap terbuka."""

        try:
            write_log(self.log, line)
        except OSError as exc:
            print(f"Catatan gagal ditulis ({type(exc).__name__}): {line}", file=sys.stderr)


def ask_consent(root: tk.Tk) -> bool:
    """Persetujuan ditekan sendiri oleh orang yang wajahnya diuji."""

    answer = tk.BooleanVar(value=False)
    frame = tk.Frame(root, bg=DARK, padx=28, pady=24)
    frame.pack()
    tk.Label(frame, text=CONSENT, justify="left", bg=DARK, fg="white", font=("Segoe UI", 14)).pack()
    buttons = tk.Frame(frame, bg=DARK)
    buttons.pack(pady=(18, 0))
    done = tk.IntVar(value=0)

    def choose(value: bool) -> None:
        answer.set(value)
        done.set(1)

    for text, value in (("Saya setuju, mulai", True), ("Batal", False)):
        tk.Button(
            buttons, text=text, font=("Segoe UI", 13), command=lambda v=value: choose(v)
        ).pack(side="left", padx=8)
    root.protocol("WM_DELETE_WINDOW", lambda: choose(False))
    root.title("ClassGate — persetujuan uji wajah")
    root.wait_variable(done)
    frame.destroy()
    return bool(answer.get())


COMPARED = ("mobilefacenet-w600k", "iresnet50-w600k")


def load_compared(manifest: Path) -> dict[str, Recognizer]:
    """Model pembanding yang sudah diunduh dan cocok sidik jarinya; yang lain dilewati."""

    found: dict[str, Recognizer] = {}
    for entry in load_manifest(manifest):
        path = entry.target_path(manifest.parent)
        if entry.nama in COMPARED and path.is_file() and sha256_file(path) == entry.sha256:
            found[entry.nama.removesuffix("-w600k")] = create_recognizer(entry.nama, path)
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.face_trial", description=__doc__)
    parser.add_argument("--source", default="env:LAB_CAMERA_RTSP_URL", help="env:NAMA atau 0")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--out-dir", type=Path, default=Path("var/lab"))
    args = parser.parse_args(argv)

    source: str | int = 0
    if args.source != "0":
        name = args.source.removeprefix("env:")
        source = os.environ.get(name, "") if args.source.startswith("env:") else ""
        if not source:
            print(f"GAGAL: {name} belum ada. Jalankan dengan --env-file .env", file=sys.stderr)
            return 2
    try:
        models = load_models(args.manifest, tau_pad=0.70, allow_trial=True)
    except ModelsUnavailable as exc:
        print(f"GAGAL: {exc}. Unduh dengan python -m tools.models", file=sys.stderr)
        return 2

    root = tk.Tk()
    if not ask_consent(root):
        print("Dibatalkan; kamera tidak dibuka.")
        return 1
    log = args.out_dir / f"wajah-{now_wib():%Y%m%d-%H%M%S}.log"
    write_log(log, "MULAI uji wajah satu orang; hanya angka, tanpa gambar")
    background = ThreadPoolExecutor(1, thread_name_prefix="pembanding")
    trial = FaceTrial(
        models, live=True, compare=load_compared(args.manifest), background=background
    )
    print("Model pembanding: " + (", ".join(trial.compare) or "tidak ada"))
    camera = Camera(OpenCVFrameSource(source), trial)
    window = Window(root, camera, log)
    camera.start()
    root.mainloop()
    del window
    camera.join(8)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
