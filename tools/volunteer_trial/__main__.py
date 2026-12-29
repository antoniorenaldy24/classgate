"""Uji relawan SC-02/SC-19: ``python -m tools.volunteer_trial`` (lihat README.md)."""

from __future__ import annotations

import argparse
import json
import os
import platform
import queue
import sys
import time
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import messagebox, ttk

from classgate_common.crypto import load_or_create_key
from classgate_common.timeutil import now_wib
from classgate_node.vision.models import ModelsUnavailable, VisionModels, load_models
from classgate_node.vision.source import OpenCVFrameSource

from tools.face_trial import DIRECTIONS
from tools.face_trial.__main__ import BAD, DARK, GOOD, VIEW, Camera, beep, load_compared
from tools.models import DEFAULT_MANIFEST
from tools.sc02 import (
    MIN_LINTASAN_KELUAR,
    MIN_LINTASAN_MASUK,
    MIN_RELAWAN,
    MIN_SERANGAN,
    Sc02Error,
    ensure_outside_repo,
)

from . import (
    ATTACKS,
    ENROLL,
    ENTER,
    KINDS,
    LEAVE,
    VARIATIONS,
    Store,
    TrialError,
    VolunteerTrial,
)
from .analyze import attacks_csv, evidence, labels_csv, report, run

DEFAULT_DATA = Path("~/classgate-data/sc02")
DEFAULT_KEY = Path("~/classgate-data/kunci/sc02.key")
DEFAULT_REPORT = Path("docs/c500/akurasi-internal.md")


class Window:
    """Operator mengisi data di sini; relawan hanya berjalan."""

    def __init__(self, root: tk.Tk, camera: Camera, trial: VolunteerTrial) -> None:
        self.root, self.camera, self.trial, self.store = root, camera, trial, trial.store
        self.last_view = time.monotonic()
        self.photo = tk.PhotoImage(width=VIEW[0], height=VIEW[1])
        self.notices: queue.Queue[str] = queue.Queue()
        self._recording = False
        self._clips = -1
        root.title("ClassGate — uji relawan")
        root.configure(bg=DARK)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.message = tk.Label(root, bg=DARK, fg="white", font=("Segoe UI", 18))
        self.message.pack(fill="x", pady=(8, 4))
        body = tk.Frame(root, bg=DARK)
        body.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        left = tk.Frame(body, bg=DARK)
        left.pack(side="left", anchor="n")
        self.canvas = tk.Label(left, image=self.photo, bg="black", width=VIEW[0], height=VIEW[1])
        self.canvas.pack()
        self.detail = tk.Label(left, bg=DARK, fg="#c8d0d8", font=("Segoe UI", 11))
        self.detail.pack(fill="x", pady=4)
        side = ttk.Frame(body, padding=10)
        side.pack(side="left", fill="both", expand=True, padx=(10, 0))
        self._volunteer_form(side)
        self._passage_form(side)
        self._progress(side)
        root.bind("<space>", lambda _: self._toggle())
        self._reload()
        root.after(50, self.refresh)

    # --- isian ---

    def _volunteer_form(self, side: ttk.Frame) -> None:
        box = ttk.LabelFrame(side, text="1. Relawan baru", padding=6)
        box.pack(fill="x")
        self.traits = {
            "terdaftar": tk.BooleanVar(value=True),
            "hijab": tk.BooleanVar(),
            "kacamata": tk.BooleanVar(),
            "tim": tk.BooleanVar(),
            "boleh_tampil": tk.BooleanVar(),
        }
        self.signed = tk.BooleanVar()
        texts = {
            "terdaftar": "Wajahnya didaftarkan",
            "hijab": "Berhijab",
            "kacamata": "Berkacamata",
            "tim": "Setuju bagian B (foto palsu)",
            "boleh_tampil": "Setuju bagian C (tampil di laporan)",
        }
        for name, variable in self.traits.items():
            self._check(box, texts[name], variable)
        self._check(box, "Formulir sudah ditandatangani", self.signed)
        self._button(box, "Tambah relawan", self._add_person)
        self._button(box, "Perbarui izin B/C relawan terpilih", self._update_consent)

    def _passage_form(self, side: ttk.Frame) -> None:
        box = ttk.LabelFrame(side, text="2. Daftar dan rekam", padding=6)
        box.pack(fill="x", pady=8)
        self.person = tk.StringVar()
        self.partner = tk.StringVar()
        self.kind = tk.StringVar(value=ENTER)
        self.variation = tk.StringVar(value=VARIATIONS[0])
        self.direction = tk.StringVar(value=self.trial.direction)
        self.line = tk.IntVar(value=round(self.trial.line_fraction * 100))
        self.people_boxes = [self._choice(box, "Relawan", self.person, ())]
        self._button(box, "Daftarkan wajah", self._enroll)
        self._choice(box, "Lintasan", self.kind, KINDS)
        self._choice(box, "Cara berjalan", self.variation, VARIATIONS)
        self.people_boxes.append(self._choice(box, "Bersama (berdua)", self.partner, ()))
        self.toggle = self._button(box, "Mulai rekam (Spasi)", self._toggle)
        self._button(box, "Hapus rekaman terakhir", self._remove_last)
        self._choice(box, "Arah masuk di layar", self.direction, tuple(DIRECTIONS), self._set_line)
        row = ttk.Frame(box)
        row.pack(fill="x", pady=2)
        ttk.Label(row, text="Letak garis (%)", width=18).pack(side="left")
        ttk.Spinbox(
            row,
            from_=10,
            to=90,
            increment=5,
            width=5,
            textvariable=self.line,
            command=self._set_line,
        ).pack(side="left")

    def _progress(self, side: ttk.Frame) -> None:
        box = ttk.LabelFrame(side, text="3. Kemajuan", padding=6)
        box.pack(fill="both", expand=True)
        columns = ("kode", "daftar", "masuk", "keluar", "foto")
        self.table = ttk.Treeview(box, columns=columns, show="headings", height=6)
        for name in columns:
            self.table.heading(name, text=name)
            self.table.column(name, width=62, anchor="center")
        self.table.pack(fill="both", expand=True)
        self.total = ttk.Label(box)
        self.total.pack(fill="x", pady=4)
        self._button(box, "Relawan mundur: hapus datanya", self._withdraw)

    @staticmethod
    def _check(parent: ttk.LabelFrame, text: str, variable: tk.BooleanVar) -> None:
        ttk.Checkbutton(parent, text=text, variable=variable, takefocus=False).pack(anchor="w")

    @staticmethod
    def _button(parent: ttk.LabelFrame, text: str, command: Callable[[], None]) -> ttk.Button:
        # Tanpa fokus, supaya Spasi selalu berarti mulai atau selesai merekam.
        button = ttk.Button(parent, text=text, command=command, takefocus=False)
        button.pack(fill="x", pady=2)
        return button

    def _choice(
        self,
        parent: ttk.LabelFrame,
        text: str,
        variable: tk.StringVar,
        values: tuple[str, ...],
        changed: Callable[[], None] | None = None,
    ) -> ttk.Combobox:
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=2)
        ttk.Label(row, text=text, width=18).pack(side="left")
        box = ttk.Combobox(row, textvariable=variable, values=values, state="readonly", width=14)
        box.pack(side="left", fill="x", expand=True)

        def chosen(_: object) -> None:
            self.root.focus_set()
            if changed is not None:
                changed()

        box.bind("<<ComboboxSelected>>", chosen)
        return box

    # --- tindakan (dijalankan di thread kamera agar tidak berebut data) ---

    def _do(self, action: Callable[[], None]) -> None:
        def guarded() -> None:
            try:
                action()
            except (TrialError, OSError) as exc:
                self.notices.put(str(exc) if isinstance(exc, TrialError) else type(exc).__name__)

        self.camera.actions.put(guarded)

    def _add_person(self) -> None:
        traits = {name: bool(variable.get()) for name, variable in self.traits.items()}
        try:
            if self.trial.recording:
                raise TrialError("Selesaikan rekaman ini dulu.")
            person = self.store.add_person(signed=bool(self.signed.get()), **traits)
        except (TrialError, OSError) as exc:
            messagebox.showerror("ClassGate", str(exc), parent=self.root)
            return
        self.signed.set(False)
        for name in ("hijab", "kacamata", "tim", "boleh_tampil"):
            self.traits[name].set(False)
        self.person.set(person.kode)
        self._reload()
        messagebox.showinfo(
            "ClassGate", f"Tulis kode {person.kode} di formulir orang ini.", parent=self.root
        )

    def _update_consent(self) -> None:
        code = self.person.get()
        team, shown = bool(self.traits["tim"].get()), bool(self.traits["boleh_tampil"].get())
        try:
            if self.trial.recording:
                raise TrialError("Selesaikan rekaman ini dulu.")
            self.store.set_consent(
                code, signed=bool(self.signed.get()), tim=team, boleh_tampil=shown
            )
        except (TrialError, OSError) as exc:
            messagebox.showerror("ClassGate", str(exc), parent=self.root)
            return
        self.signed.set(False)
        self.traits["tim"].set(False)
        self.traits["boleh_tampil"].set(False)
        text = f"{code}: bagian B {'ya' if team else 'tidak'}, C {'ya' if shown else 'tidak'}."
        messagebox.showinfo("ClassGate", text, parent=self.root)

    def _enroll(self) -> None:
        code = self.person.get()
        self._do(lambda: self.trial.start_enrollment(code, time.monotonic()))

    def _toggle(self) -> None:
        if self.trial.recording:
            self._do(self.trial.stop)
            return
        kind, code = self.kind.get(), self.person.get()
        variation, partner = self.variation.get(), self.partner.get()
        self._do(lambda: self.trial.start_passage(kind, code, variation, time.monotonic(), partner))

    def _remove_last(self) -> None:
        if self.trial.recording or not self.store.clips:
            return
        clip = self.store.clips[-1]
        text = f"Hapus rekaman terakhir: {'+'.join(clip.orang)} {clip.jenis}?"
        if messagebox.askyesno("ClassGate", text, parent=self.root):
            self._do(lambda: self._removed())

    def _removed(self) -> None:
        self.store.remove_last()
        self.trial.message = "Rekaman terakhir dihapus."

    def _withdraw(self) -> None:
        code = self.person.get()
        if self.trial.recording or code not in self.store.people:
            return
        text = f"Hapus {code} dan semua rekaman yang memuatnya? Tidak bisa dibatalkan."
        if messagebox.askyesno("ClassGate", text, parent=self.root):

            def remove() -> None:
                count = self.store.withdraw(code)
                self.trial.message = f"{code} dan {count} rekamannya dihapus."

            self._do(remove)
            self.person.set("")

    def _set_line(self) -> None:
        fraction, direction = self.line.get() / 100, self.direction.get()
        self._do(lambda: self.trial.set_line(fraction, direction))

    # --- tampilan ---

    def _reload(self) -> None:
        codes = tuple(self.store.people)
        for box in self.people_boxes:
            box.configure(values=codes)
        self.table.delete(*self.table.get_children())
        attacks = 0
        for code, person in self.store.people.items():
            fake = self.store.count(code, *ATTACKS)
            attacks += fake
            enrolled = (
                ("sudah" if self.store.enrolled(code) else "BELUM")
                if (person.terdaftar)
                else "tidak"
            )
            self.table.insert(
                "",
                "end",
                values=(
                    code,
                    enrolled,
                    f"{self.store.count(code, ENTER)}/{MIN_LINTASAN_MASUK}",
                    f"{self.store.count(code, LEAVE)}/{MIN_LINTASAN_KELUAR}",
                    fake or "",
                ),
            )
        known = sum(person.terdaftar for person in self.store.people.values())
        self.total.configure(
            text=f"Relawan {len(codes)}/{MIN_RELAWAN} (didaftarkan {known}, tidak"
            f" {len(codes) - known})  |  foto palsu {attacks}/{MIN_SERANGAN}"
        )
        self._clips = len(self.store.clips)

    def refresh(self) -> None:
        while not self.notices.empty():
            messagebox.showwarning("ClassGate", self.notices.get(), parent=self.root)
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
            self.message.configure(text=sight.message, fg=GOOD if sight.good else "white")
            text = f"wajah terlihat: {len(sight.boxes)}"
            if sight.quality is not None:
                text += f"   |   lebar {sight.quality.width_px:.0f} px (minimal 80)"
                if sight.quality.yaw_deg is not None:
                    text += f"   |   menoleh {sight.quality.yaw_deg:+.0f}°"
            self.detail.configure(text=text)
        recording = self.trial.recording
        if recording != self._recording:
            self._recording = recording
            self.toggle.configure(text="Selesai (Spasi)" if recording else "Mulai rekam (Spasi)")
            if recording:
                beep((1200, 150))
            else:
                beep((900, 120), (1300, 200)) if self.trial.good else beep((400, 200), (400, 200))
        if len(self.store.clips) != self._clips:
            self._reload()
        self.root.after(50, self.refresh)

    def close(self) -> None:
        if self.trial.recording and not messagebox.askyesno(
            "ClassGate", "Rekaman masih berjalan dan akan dibuang. Tutup?", parent=self.root
        ):
            return
        self.camera.source.close()
        self.camera.join(5)
        if self.trial.recording:
            self.trial.discard()
        self.root.destroy()


def _outside(path: Path, label: str) -> Path:
    return ensure_outside_repo(path.expanduser(), label)


def _record(args: argparse.Namespace, store: Store, models: VisionModels) -> int:
    source: str | int = 0
    if args.source != "0":
        name = args.source.removeprefix("env:")
        source = os.environ.get(name, "") if args.source.startswith("env:") else ""
        if not source:
            print(f"GAGAL: {name} belum ada. Jalankan dengan --env-file .env", file=sys.stderr)
            return 2
    trial = VolunteerTrial(models, store)
    if store.clips:
        trial.set_line(store.clips[-1].garis, store.clips[-1].arah)
    root = tk.Tk()
    camera = Camera(OpenCVFrameSource(source), trial)  # type: ignore[arg-type]
    window = Window(root, camera, trial)
    camera.start()
    root.mainloop()
    del window
    print(f"Rekaman terenkripsi: {store.root} ({len(store.clips)} klip)")
    return 0


def _report(args: argparse.Namespace, store: Store, models: VisionModels) -> int:
    if not any(clip.jenis != ENROLL for clip in store.clips):
        print("GAGAL: belum ada rekaman lintasan.", file=sys.stderr)
        return 2
    line = None if args.garis is None else (args.garis / 100, args.arah)
    data = run(
        store,
        models,
        load_compared(args.manifest),
        line=line,
        progress=lambda text: print(text, file=sys.stderr),
    )
    machine = args.mesin or f"{platform.system()} {platform.machine()}, {os.cpu_count()} CPU"
    text, summary = report(data, machine=machine, today=f"{now_wib():%Y-%m-%d}")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8", newline="\n")
    numbers = store.root / "akurasi-internal.json"
    numbers.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    (store.root / "labels.csv").write_text(labels_csv(data), encoding="utf-8", newline="\n")
    (store.root / "log-serangan.csv").write_text(attacks_csv(data), encoding="utf-8", newline="\n")
    print(f"Laporan: {args.out}\nLabel dan angka: {store.root}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.volunteer_trial", description=__doc__)
    parser.add_argument(
        "perintah", nargs="?", default="rekam", choices=("rekam", "laporan", "bukti")
    )
    parser.add_argument("--source", default="env:LAB_CAMERA_RTSP_URL", help="env:NAMA atau 0")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA, help="folder di luar repo")
    parser.add_argument("--key-file", type=Path, default=DEFAULT_KEY)
    parser.add_argument("--out", type=Path, default=DEFAULT_REPORT, help="tujuan laporan")
    parser.add_argument("--garis", type=float, help="ganti letak garis (%%) untuk semua klip")
    parser.add_argument("--arah", default="turun", choices=tuple(DIRECTIONS))
    parser.add_argument("--mesin", default="", help="nama mesin di laporan")
    args = parser.parse_args(argv)
    try:
        folder = _outside(args.data, "folder rekaman")
        key_file = _outside(args.key_file, "berkas kunci")
        if not key_file.exists() and (folder / "data.json").exists():
            raise Sc02Error("kunci rekaman tidak ditemukan; jangan membuat kunci baru")
        store = Store(folder, load_or_create_key(key_file))
    except PermissionError:
        print(
            f"GAGAL: Windows menolak program ini menulis ke {args.data}.\n"
            "Lihat 'Folder rekaman ditolak' di tools/volunteer_trial/README.md.",
            file=sys.stderr,
        )
        return 2
    except (OSError, ValueError) as exc:
        reason = str(exc) if isinstance(exc, Sc02Error) else type(exc).__name__
        print(f"GAGAL: folder rekaman tidak bisa dipakai ({reason}).", file=sys.stderr)
        return 2
    try:
        models = load_models(args.manifest, tau_pad=0.70, allow_trial=True)
    except ModelsUnavailable as exc:
        print(f"GAGAL: {exc}. Unduh dengan python -m tools.models", file=sys.stderr)
        return 2
    if args.perintah == "laporan":
        return _report(args, store, models)
    if args.perintah == "bukti":
        for path in evidence(store, models, folder / "bukti"):
            print(path)
        return 0
    return _record(args, store, models)


if __name__ == "__main__":
    raise SystemExit(main())
