"""Uji registri dan pengunduh model ONNX SC-17 tanpa jaringan/data asli."""

from __future__ import annotations

import hashlib
import io
import re
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from classgate_node.vision.detector import ScrfdFaceDetector, YuNetFaceDetector
from classgate_node.vision.pad import MiniFASNetPad
from classgate_node.vision.recognize import (
    IResNet50Recognizer,
    MobileFaceNetRecognizer,
    SFaceRecognizer,
)

import tools.models as models_module
from tools.models import (
    DEFAULT_DEST,
    DEFAULT_MANIFEST,
    FetchResult,
    ModelEntry,
    ModelRegistryError,
    fetch_models,
    filter_entries,
    load_manifest,
    sha256_file,
)
from tools.models.__main__ import main as models_main

PAYLOAD = b"bobot-model-sintetis"
LOCKED_MODEL_VERSIONS = {
    "yunet": "yunet",
    "scrfd-500m": "scrfd-500m",
    "sface-w600k": "sface-w600k-v1",
    "mobilefacenet-w600k": "mobilefacenet-w600k-v1",
    "iresnet50-w600k": "iresnet50-w600k-v1",
    "minifasnet-v2": "minifasnet-v2",
}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def make_entry(**overrides: object) -> dict[str, object]:
    entry: dict[str, object] = {
        "nama": "contoh",
        "versi": "v1",
        "peran": "recognizer",
        "model_version": "contoh-v1",
        "berkas": "contoh.onnx",
        "sha256": sha256(PAYLOAD),
        "lisensi": "MIT",
        "sumber_unduh": "https://contoh.invalid/contoh.onnx",
        "catatan": "data sintetis untuk uji",
    }
    entry.update(overrides)
    return entry


def write_manifest(path: Path, entries: list[object]) -> Path:
    path.write_text(yaml.safe_dump({"models": entries}, sort_keys=False), encoding="utf-8")
    return path


class FakeResponse:
    def __init__(self, payload: bytes) -> None:
        self._stream = io.BytesIO(payload)
        self.closed = False

    def read(self, size: int = -1) -> bytes:
        return self._stream.read(size)

    def close(self) -> None:
        self.closed = True


def make_opener(
    mapping: dict[str, bytes],
    calls: list[str],
    responses: list[FakeResponse] | None = None,
) -> Callable[[str], FakeResponse]:
    def opener(url: str) -> FakeResponse:
        calls.append(url)
        if url not in mapping:
            raise OSError(f"URL palsu tidak tersedia: {url}")
        response = FakeResponse(mapping[url])
        if responses is not None:
            responses.append(response)
        return response

    return opener


def make_zip(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, payload in members.items():
            archive.writestr(name, payload)
    return buffer.getvalue()


def test_repository_manifest_locks_model_versions_and_licenses() -> None:
    entries = load_manifest(DEFAULT_MANIFEST)
    assert Path("models/manifest.yaml") == DEFAULT_MANIFEST
    assert Path("models") == DEFAULT_DEST
    by_name = {entry.nama: entry for entry in entries}
    assert set(by_name) == set(LOCKED_MODEL_VERSIONS)
    assert {entry.nama: entry.model_version for entry in entries} == LOCKED_MODEL_VERSIONS

    runtime_versions = {
        "yunet": YuNetFaceDetector.model_version,
        "scrfd-500m": ScrfdFaceDetector.model_version,
        "sface-w600k": SFaceRecognizer.model_version,
        "mobilefacenet-w600k": MobileFaceNetRecognizer.model_version,
        "iresnet50-w600k": IResNet50Recognizer.model_version,
        "minifasnet-v2": MiniFASNetPad.model_version,
    }
    assert runtime_versions == LOCKED_MODEL_VERSIONS

    expected_role_and_file = {
        "yunet": ("detector", "yunet.onnx"),
        "scrfd-500m": ("detector", "scrfd-500m.onnx"),
        "sface-w600k": ("recognizer", "sface.onnx"),
        "mobilefacenet-w600k": ("recognizer", "mobilefacenet.onnx"),
        "iresnet50-w600k": ("recognizer", "iresnet50.onnx"),
        "minifasnet-v2": ("pad", "minifasnet.onnx"),
    }
    for name, (role, filename) in expected_role_and_file.items():
        entry = by_name[name]
        assert entry.peran == role
        assert entry.berkas == filename
        assert re.fullmatch(r"[0-9a-f]{64}", entry.sha256)
        assert entry.sumber_unduh.startswith("https://")
        assert entry.lisensi
        assert entry.versi
        assert entry.catatan

    assert by_name["yunet"].lisensi == "MIT"
    assert by_name["sface-w600k"].lisensi == "Apache-2.0"
    for name in ("scrfd-500m", "mobilefacenet-w600k", "iresnet50-w600k"):
        assert "non-komersial" in by_name[name].lisensi.lower()
        assert by_name[name].arsip_anggota is not None
        assert by_name[name].sha256_arsip is not None
        assert "/releases/download/" in by_name[name].sumber_unduh
    assert "belum" in by_name["minifasnet-v2"].lisensi.lower()

    for name in ("yunet", "sface-w600k", "minifasnet-v2"):
        entry = by_name[name]
        assert entry.arsip_anggota is None
        assert entry.sha256_arsip is None
        assert re.search(r"/[0-9a-f]{40}/", entry.sumber_unduh)
        assert "github" in entry.sumber_unduh

    assert len({entry.berkas for entry in entries}) == len(entries)


def test_node_loader_uses_manifest_model_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from classgate_node.vision import models as vision_models

    payload = b"isi-model"
    rows = []
    for role, filename in (
        ("detector", "d.onnx"),
        ("recognizer", "r.onnx"),
        ("pad", "p.onnx"),
    ):
        (tmp_path / filename).write_bytes(payload)
        rows.append(
            {
                "nama": f"contoh-{role}",
                "versi": "tampilan-v1",
                "peran": role,
                "status": "terkunci",
                "berkas": filename,
                "sha256": sha256(payload),
            }
        )
    rows[-1]["model_version"] = "minifasnet-v2"
    manifest = write_manifest(tmp_path / "manifest.yaml", rows)
    captured: dict[str, str] = {}

    def fake_pad(path: Path, *, tau_pad: float, model_version: str) -> str:
        captured["model_version"] = model_version
        return "pad"

    monkeypatch.setattr(vision_models, "create_detector", lambda *args, **kwargs: "detector")
    monkeypatch.setattr(vision_models, "create_recognizer", lambda *args, **kwargs: "recognizer")
    monkeypatch.setattr(vision_models, "MiniFASNetPad", fake_pad)

    loaded = vision_models.load_models(manifest, tau_pad=0.7)
    assert captured["model_version"] == "minifasnet-v2"
    assert loaded.detector == "detector"
    assert loaded.recognizer == "recognizer"
    assert loaded.pad == "pad"


def test_repository_manifest_can_be_loaded_by_the_node(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Manifest asli memuat beberapa kandidat per peran; alat lab memakai yang ``uji``."""

    from classgate_node.vision import models as vision_models

    monkeypatch.setattr(vision_models, "_entry_path", lambda root, entry: entry["berkas"])
    monkeypatch.setattr(
        vision_models, "create_detector", lambda name, *, model_path: (name, model_path)
    )
    monkeypatch.setattr(vision_models, "create_recognizer", lambda name, path: (name, path))
    monkeypatch.setattr(vision_models, "MiniFASNetPad", lambda path, **_: path)

    loaded = vision_models.load_models(DEFAULT_MANIFEST, tau_pad=0.7, allow_trial=True)
    assert loaded.detector == ("yunet", "yunet.onnx")
    assert loaded.recognizer == ("sface-w600k", "sface.onnx")
    assert loaded.pad == "minifasnet.onnx"

    text = DEFAULT_MANIFEST.read_text(encoding="utf-8").replace("status: uji", "status: aneh", 1)
    broken = tmp_path / "manifest.yaml"
    broken.write_text(text, encoding="utf-8")
    with pytest.raises(ModelRegistryError, match="status"):
        load_manifest(broken)


def test_hash_file_matches_hashlib(tmp_path: Path) -> None:
    path = tmp_path / "contoh.bin"
    path.write_bytes(b"x" * (1024 * 1024 + 7))
    assert sha256_file(path) == hashlib.sha256(path.read_bytes()).hexdigest()


def test_load_manifest_dataclass_and_filter(tmp_path: Path) -> None:
    manifest = write_manifest(
        tmp_path / "manifest.yaml",
        [
            make_entry(),
            make_entry(
                nama="kedua",
                model_version="kedua-v1",
                berkas="kedua.onnx",
                peran="pad",
                sumber_unduh="https://contoh.invalid/kedua.onnx",
            ),
        ],
    )
    entries = load_manifest(manifest)
    assert entries[0] == ModelEntry(
        nama="contoh",
        versi="v1",
        peran="recognizer",
        model_version="contoh-v1",
        berkas="contoh.onnx",
        sha256=sha256(PAYLOAD),
        lisensi="MIT",
        sumber_unduh="https://contoh.invalid/contoh.onnx",
        catatan="data sintetis untuk uji",
    )
    assert filter_entries(entries) == entries
    assert filter_entries(entries, []) == entries
    assert filter_entries(entries, ["kedua"]) == (entries[1],)
    with pytest.raises(ModelRegistryError, match="tidak dikenal"):
        filter_entries(entries, ["tidak-ada"])


def test_load_manifest_rejects_invalid_documents(tmp_path: Path) -> None:
    manifest = tmp_path / "manifest.yaml"

    def expect_invalid_entries(entries: list[object]) -> None:
        write_manifest(manifest, entries)
        with pytest.raises(ModelRegistryError):
            load_manifest(manifest)

    def expect_invalid_text(text: str) -> None:
        manifest.write_text(text, encoding="utf-8")
        with pytest.raises(ModelRegistryError):
            load_manifest(manifest)

    expect_invalid_text("models: [")
    expect_invalid_text("- hanya-daftar\n")
    expect_invalid_text("lain: []\n")
    expect_invalid_text("models: []\n")
    expect_invalid_text("models: bukan-daftar\n")

    expect_invalid_entries(["bukan-mapping"])
    for field in ("nama", "versi", "peran", "model_version", "berkas", "sha256", "lisensi"):
        missing = make_entry()
        del missing[field]
        expect_invalid_entries([missing])

    missing_url = make_entry()
    del missing_url["sumber_unduh"]
    expect_invalid_entries([missing_url])
    expect_invalid_entries([make_entry(field_tidak_dikenal="x")])
    expect_invalid_entries([make_entry(catatan=" ")])
    expect_invalid_entries([make_entry(peran="lain")])
    expect_invalid_entries([make_entry(nama=" ")])
    expect_invalid_entries([make_entry(sha256="A" * 64)])
    expect_invalid_entries([make_entry(sha256="a" * 63)])

    for filename in (
        ".onnx",
        ".tersembunyi.onnx",
        "sub/model.onnx",
        "../model.onnx",
        "sub\\model.onnx",
        "C:model.onnx",
        "model.txt",
        "model.onnx.txt",
    ):
        expect_invalid_entries([make_entry(berkas=filename)])

    for url in (
        "http://contoh.invalid/model.onnx",
        "ftp://contoh.invalid/model.onnx",
        "https://user:rahasia@contoh.invalid/model.onnx",
        "https://contoh.invalid/model dengan spasi.onnx",
        "bukan-url",
        "",
    ):
        expect_invalid_entries([make_entry(sumber_unduh=url)])

    for member in ("../model.onnx", "/model.onnx", "a\\b.onnx", "a//b.onnx", "a/./b.onnx", ""):
        expect_invalid_entries([make_entry(arsip_anggota=member)])
    expect_invalid_entries([make_entry(arsip_anggota="model.onnx")])
    expect_invalid_entries([make_entry(sha256_arsip="a" * 64)])
    expect_invalid_entries([make_entry(arsip_anggota="model.onnx", sha256_arsip="A" * 64)])

    expect_invalid_entries([make_entry(), make_entry()])
    expect_invalid_entries([make_entry(), make_entry(model_version="dua-v1", berkas="dua.onnx")])
    expect_invalid_entries([make_entry(), make_entry(nama="dua", berkas="dua.onnx")])
    expect_invalid_entries([make_entry(), make_entry(nama="dua", model_version="dua-v1")])


def test_fetch_direct_skip_replace_force_and_cleanup(tmp_path: Path) -> None:
    manifest = write_manifest(tmp_path / "manifest.yaml", [make_entry()])
    entries = load_manifest(manifest)
    dest = tmp_path / "models"
    url = "https://contoh.invalid/contoh.onnx"
    calls: list[str] = []
    responses: list[FakeResponse] = []
    opener = make_opener({url: PAYLOAD}, calls, responses)

    first = fetch_models(entries, dest, opener=opener)
    assert first == [
        FetchResult(
            nama="contoh",
            berkas="contoh.onnx",
            path=dest / "contoh.onnx",
            status="diunduh",
            sha256=sha256(PAYLOAD),
        )
    ]
    assert calls == [url]
    assert len(responses) == 1 and responses[0].closed is True
    assert (dest / "contoh.onnx").read_bytes() == PAYLOAD
    assert sorted(path.name for path in dest.iterdir()) == ["contoh.onnx"]

    def forbidden_opener(url_arg: str) -> Any:
        raise AssertionError(f"tidak boleh mengunduh ulang: {url_arg}")

    second = fetch_models(entries, dest, opener=forbidden_opener)
    assert second[0].status == "sudah-ada"
    assert calls == [url]

    (dest / "contoh.onnx").write_bytes(b"rusak")
    third = fetch_models(entries, dest, opener=opener)
    assert third[0].status == "diunduh"
    assert calls == [url, url]
    assert (dest / "contoh.onnx").read_bytes() == PAYLOAD

    forced = fetch_models(entries, dest, force=True, opener=opener)
    assert forced[0].status == "diunduh"
    assert calls == [url, url, url]
    assert sorted(path.name for path in dest.iterdir()) == ["contoh.onnx"]


def test_fetch_rejects_hash_mismatch_and_non_regular_target(tmp_path: Path) -> None:
    entry = make_entry(sha256=sha256(b"isi-lain"))
    manifest = write_manifest(tmp_path / "manifest.yaml", [entry])
    entries = load_manifest(manifest)
    dest = tmp_path / "models"
    url = "https://contoh.invalid/contoh.onnx"
    calls: list[str] = []
    opener = make_opener({url: PAYLOAD}, calls)

    with pytest.raises(ModelRegistryError, match="sha256 tidak cocok"):
        fetch_models(entries, dest, opener=opener)
    assert calls == [url]
    assert list(dest.iterdir()) == []

    good_entries = load_manifest(write_manifest(tmp_path / "good.yaml", [make_entry()]))
    target = dest / "contoh.onnx"
    target.mkdir()
    with pytest.raises(ModelRegistryError, match="bukan berkas biasa"):
        fetch_models(good_entries, dest, opener=opener)
    assert calls == [url]


def test_fetch_archive_member_success_and_failures(tmp_path: Path) -> None:
    member_payload = b"isi-anggota-zip"
    archive = make_zip({"paket/det_500m.onnx": member_payload, "paket/lain.txt": b"x"})
    url = "https://contoh.invalid/buffalo.zip"
    entry = make_entry(
        nama="arsip",
        model_version="arsip-v1",
        berkas="arsip.onnx",
        sha256=sha256(member_payload),
        arsip_anggota="paket/det_500m.onnx",
        sha256_arsip=sha256(archive),
        sumber_unduh=url,
    )
    entries = load_manifest(write_manifest(tmp_path / "manifest.yaml", [entry]))
    dest = tmp_path / "models"
    calls: list[str] = []
    responses: list[FakeResponse] = []
    result = fetch_models(
        entries,
        dest,
        opener=make_opener({url: archive}, calls, responses),
    )
    assert result[0].status == "diunduh"
    assert (dest / "arsip.onnx").read_bytes() == member_payload
    assert sorted(path.name for path in dest.iterdir()) == ["arsip.onnx"]
    assert len(responses) == 1 and responses[0].closed is True

    wrong_archive = make_entry(
        **{**entry, "sha256_arsip": sha256(b"arsip-lain")},
    )
    bad_entries = load_manifest(write_manifest(tmp_path / "bad1.yaml", [wrong_archive]))
    with pytest.raises(ModelRegistryError, match="sha256 arsip tidak cocok"):
        fetch_models(bad_entries, tmp_path / "bad1", opener=make_opener({url: archive}, []))
    assert list((tmp_path / "bad1").iterdir()) == []

    wrong_member = make_entry(**{**entry, "sha256": sha256(b"isi-salah")})
    bad_entries = load_manifest(write_manifest(tmp_path / "bad2.yaml", [wrong_member]))
    with pytest.raises(ModelRegistryError, match="sha256 tidak cocok"):
        fetch_models(bad_entries, tmp_path / "bad2", opener=make_opener({url: archive}, []))
    assert list((tmp_path / "bad2").iterdir()) == []

    missing_member = make_entry(**{**entry, "arsip_anggota": "paket/tidak-ada.onnx"})
    bad_entries = load_manifest(write_manifest(tmp_path / "bad3.yaml", [missing_member]))
    with pytest.raises(ModelRegistryError, match="tidak ditemukan"):
        fetch_models(bad_entries, tmp_path / "bad3", opener=make_opener({url: archive}, []))
    assert list((tmp_path / "bad3").iterdir()) == []

    not_zip = b"bukan zip"
    corrupt_entry = make_entry(**{**entry, "sha256_arsip": sha256(not_zip)})
    bad_entries = load_manifest(write_manifest(tmp_path / "bad4.yaml", [corrupt_entry]))
    with pytest.raises(ModelRegistryError, match="rusak atau bukan zip"):
        fetch_models(bad_entries, tmp_path / "bad4", opener=make_opener({url: not_zip}, []))
    assert list((tmp_path / "bad4").iterdir()) == []


def test_fetch_force_failure_keeps_existing_valid_file(tmp_path: Path) -> None:
    manifest = write_manifest(tmp_path / "manifest.yaml", [make_entry()])
    entries = load_manifest(manifest)
    dest = tmp_path / "models"
    url = "https://contoh.invalid/contoh.onnx"
    fetch_models(entries, dest, opener=make_opener({url: PAYLOAD}, []))
    with pytest.raises(ModelRegistryError, match="sha256 tidak cocok"):
        fetch_models(
            entries,
            dest,
            force=True,
            opener=make_opener({url: b"unduhan-rusak"}, []),
        )
    assert (dest / "contoh.onnx").read_bytes() == PAYLOAD
    assert sorted(path.name for path in dest.iterdir()) == ["contoh.onnx"]


def test_cli_main_downloads_reports_and_handles_errors(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    manifest = write_manifest(tmp_path / "manifest.yaml", [make_entry()])
    dest = tmp_path / "out"
    url = "https://contoh.invalid/contoh.onnx"
    calls: list[str] = []
    opener = make_opener({url: PAYLOAD}, calls)
    monkeypatch.setattr(models_module, "_default_opener", opener)

    assert models_main(["--manifest", str(manifest), "--dest", str(dest), "--only", "contoh"]) == 0
    output = capsys.readouterr().out
    assert "[diunduh] contoh" in output
    assert "1 model siap" in output
    assert (dest / "contoh.onnx").read_bytes() == PAYLOAD

    assert models_main(["--manifest", str(manifest), "--dest", str(dest)]) == 0
    output = capsys.readouterr().out
    assert "[sudah ada] contoh" in output
    assert calls == [url]

    assert models_main(["--manifest", str(manifest), "--dest", str(dest), "--only", "x"]) == 2
    captured = capsys.readouterr()
    assert "model tidak dikenal: x" in captured.err
    assert captured.out == ""

    assert models_main(["--manifest", str(tmp_path / "hilang.yaml"), "--dest", str(dest)]) == 2
    captured = capsys.readouterr()
    assert "error:" in captured.err
    assert captured.out == ""

    bad_manifest = tmp_path / "rusak.yaml"
    bad_manifest.write_text("models: []\n", encoding="utf-8")
    assert models_main(["--manifest", str(bad_manifest), "--dest", str(dest)]) == 2
    assert "manifest tidak memuat model" in capsys.readouterr().err
