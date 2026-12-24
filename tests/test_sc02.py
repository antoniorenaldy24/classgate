"""Uji alat SC-02 dengan data sintetis (tanpa wajah, relawan, atau video asli)."""

from __future__ import annotations

import io
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from classgate_common.crypto import generate_key
from classgate_common.timeutil import WIB, format_timestamp

from tools.sc02 import (
    CONTAINER_MAGIC,
    Sc02Error,
    build_record_command,
    create_key_file,
    decrypt_file,
    encrypt_file,
    load_sc02_key,
    record_rtsp_encrypted,
    resolve_rtsp_source,
    validate_attack_csv,
    validate_labels_csv,
)
from tools.sc02.__main__ import main


def build_labels(
    *,
    identities: int = 15,
    unregistered: int = 5,
    masuk: int = 10,
    keluar: int = 3,
) -> str:
    base = datetime(2027, 1, 11, 7, 0, tzinfo=WIB)
    rows: list[str] = []
    for index in range(1, identities + 1):
        identitas = f"R{index:02d}"
        terdaftar = "tidak" if index > identities - unregistered else "ya"
        offset = (index - 1) * 120
        for step in range(masuk):
            waktu = format_timestamp(base + timedelta(seconds=offset + step * 5))
            rows.append(f"{waktu},{identitas},masuk,{terdaftar}")
        for step in range(keluar):
            waktu = format_timestamp(base + timedelta(seconds=offset + 70 + step * 5))
            rows.append(f"{waktu},{identitas},keluar,{terdaftar}")
    rows.sort()
    return "waktu,identitas,arah,terdaftar\n" + "\n".join(rows) + "\n"


def build_attacks(*, count: int = 40, foto_cetak: int = 20) -> str:
    base = datetime(2027, 1, 11, 8, 0, tzinfo=WIB)
    lines = ["waktu,identitas,media,catatan"]
    for index in range(count):
        media = "foto_cetak" if index < foto_cetak else "layar_ponsel"
        identitas = f"R{(index % 5) + 1:02d}"
        waktu = format_timestamp(base + timedelta(seconds=index * 3))
        lines.append(f"{waktu},{identitas},{media},uji-{index}")
    return "\n".join(lines) + "\n"


class FakeProcess:
    def __init__(
        self,
        stdout: bytes,
        *,
        stderr: bytes = b"",
        returncode: int = 0,
    ) -> None:
        self.stdout = io.BytesIO(stdout)
        self.stderr = io.BytesIO(stderr)
        self.returncode: int | None = None
        self._final_returncode = returncode

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        self.returncode = self._final_returncode
        return self.returncode

    def terminate(self) -> None:
        self.returncode = -15

    def kill(self) -> None:
        self.returncode = -9


def test_valid_labels_csv_passes_sc02_requirements() -> None:
    report = validate_labels_csv(build_labels())
    assert report.passed
    assert report.total_rows == 195
    assert report.total_masuk == 150
    assert report.total_keluar == 45
    assert len(report.identities) == 15
    assert report.registered == 10
    assert report.unregistered == 5
    assert report.identities[0].identitas == "R01"
    assert report.identities[0].masuk == 10
    assert report.identities[0].keluar == 3
    assert report.warnings == ()


def test_labels_csv_requires_fifteen_volunteers_and_track_counts() -> None:
    report = validate_labels_csv(build_labels(identities=14))
    assert not report.passed
    assert any("jumlah relawan 14 < 15" in error for error in report.errors)

    short = validate_labels_csv(build_labels(keluar=2))
    assert not short.passed
    assert any("R01: lintasan keluar 2 < 3" in error for error in short.errors)

    short_entry = validate_labels_csv(build_labels(masuk=9))
    assert not short_entry.passed
    assert any("R01: lintasan masuk 9 < 10" in error for error in short_entry.errors)


def test_labels_csv_requires_about_one_third_unregistered() -> None:
    too_few = validate_labels_csv(build_labels(unregistered=4))
    assert not too_few.passed
    assert too_few.unregistered == 4
    assert any("relawan tidak terdaftar 4 < 5" in error for error in too_few.errors)

    passing = validate_labels_csv(build_labels(unregistered=5))
    assert passing.passed
    assert passing.unregistered == 5


def test_labels_csv_rejects_inconsistent_registered_and_duplicate_rows() -> None:
    inconsistent_text = build_labels().replace("R01,masuk,ya", "R01,masuk,tidak", 1)
    inconsistent = validate_labels_csv(inconsistent_text)
    assert not inconsistent.passed
    assert any("R01: nilai terdaftar tidak konsisten" in error for error in inconsistent.errors)

    lines = build_labels().splitlines()
    duplicate_text = "\n".join([*lines, lines[1]]) + "\n"
    duplicate = validate_labels_csv(duplicate_text)
    assert not duplicate.passed
    assert any("baris ganda" in error for error in duplicate.errors)


@pytest.mark.parametrize(
    ("text", "match"),
    [
        (
            "waktu,identitas,arah,terdaftar\n2027-01-11T07:00:05,R01,masuk,ya\n",
            "zona waktu",
        ),
        (
            "waktu,identitas,arah,terdaftar\n2027-01-11T07:00:05+07:00,Budi,masuk,ya\n",
            "pseudonim",
        ),
        (
            "waktu,identitas,arah,terdaftar\n"
            "2027-01-11T07:00:05+07:00,R01,masuk,ya\n"
            "2027-01-11T07:00:06+07:00,R01,masuk,true\n",
            "terdaftar harus",
        ),
        (
            "waktu,identitas,arah,terdaftar\n2027-01-11T07:00:05+07:00,R00,masuk,ya\n",
            "pseudonim",
        ),
        (
            "waktu,identitas,arah,terdaftar,catatan\n"
            "2027-01-11T07:00:05+07:00,R01,masuk,ya,contoh\n",
            "kolom tidak dikenal",
        ),
        (
            "waktu,identitas,arah\n2027-01-11T07:00:05+07:00,R01,masuk\n",
            "tidak memuat kolom",
        ),
    ],
)
def test_labels_csv_rejects_invalid_format_without_real_identity(text: str, match: str) -> None:
    with pytest.raises(Sc02Error, match=match):
        validate_labels_csv(text)


def test_attack_log_requires_forty_and_both_media() -> None:
    report = validate_attack_csv(build_attacks())
    assert report.passed
    assert report.total == 40
    assert (report.foto_cetak, report.layar_ponsel) == (20, 20)
    assert report.identities == ("R01", "R02", "R03", "R04", "R05")

    few = validate_attack_csv(build_attacks(count=39))
    assert not few.passed
    assert any("jumlah serangan 39 < 40" in error for error in few.errors)

    only_print = validate_attack_csv(build_attacks(count=40, foto_cetak=40))
    assert not only_print.passed
    assert any("layar_ponsel belum diuji" in error for error in only_print.errors)


def test_attack_log_rejects_bad_media_and_duplicates() -> None:
    with pytest.raises(Sc02Error, match="media harus"):
        validate_attack_csv("waktu,identitas,media\n2027-01-11T08:00:00+07:00,R01,cetak3d\n")

    lines = build_attacks().splitlines()
    duplicate = "\n".join([*lines, lines[1]]) + "\n"
    report = validate_attack_csv(duplicate)
    assert not report.passed
    assert any("baris ganda" in error for error in report.errors)


def test_validate_cli_writes_json_summary(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    labels_path = tmp_path / "labels.csv"
    labels_path.write_text(build_labels(), encoding="utf-8")
    json_path = tmp_path / "laporan.json"
    code = main(["validate-labels", "--file", str(labels_path), "--json", str(json_path)])
    output = capsys.readouterr().out
    assert code == 0
    assert "LULUS" in output
    assert "Relawan: 15" in output
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["lulus"] is True
    assert payload["relawan"] == 15

    bad_path = tmp_path / "salah.csv"
    bad_path.write_text(build_labels(unregistered=4), encoding="utf-8")
    assert main(["validate-labels", "--file", str(bad_path)]) == 2

    attacks_path = tmp_path / "serangan.csv"
    attacks_path.write_text(build_attacks(), encoding="utf-8")
    assert main(["validate-attacks", "--file", str(attacks_path)]) == 0


def test_encrypted_container_roundtrip_and_integrity(tmp_path: Path) -> None:
    key = generate_key()
    plain = (b"data-sintetis-tanpa-wajah-" * 500) + bytes(range(256))
    source = tmp_path / "sintetis.bin"
    source.write_bytes(plain)
    encrypted = tmp_path / "rekaman.cgv"
    decrypted = tmp_path / "hasil.bin"

    stats = encrypt_file(source, encrypted, key, chunk_bytes=128)
    assert stats.plaintext_bytes == len(plain)
    assert stats.chunks == (len(plain) + 127) // 128
    raw = encrypted.read_bytes()
    assert raw[: len(CONTAINER_MAGIC)] == CONTAINER_MAGIC
    assert b"data-sintetis" not in raw

    out_stats = decrypt_file(encrypted, decrypted, key)
    assert out_stats == stats
    assert decrypted.read_bytes() == plain

    wrong = tmp_path / "salah.bin"
    with pytest.raises(Sc02Error, match="kunci salah"):
        decrypt_file(encrypted, wrong, generate_key())
    assert not wrong.exists()

    tampered = bytearray(raw)
    tampered[len(CONTAINER_MAGIC) + 4 + 5] ^= 0x01
    tampered_path = tmp_path / "rusak.cgv"
    tampered_path.write_bytes(tampered)
    with pytest.raises(Sc02Error, match="kunci salah|rusak"):
        decrypt_file(tampered_path, tmp_path / "rusak.bin", key)

    truncated = tmp_path / "terpotong.cgv"
    truncated.write_bytes(raw[:-10])
    with pytest.raises(Sc02Error, match="terpotong"):
        decrypt_file(truncated, tmp_path / "terpotong.bin", key)

    extra = tmp_path / "ekstra.cgv"
    extra.write_bytes(raw + b"x")
    with pytest.raises(Sc02Error, match="setelah penanda akhir"):
        decrypt_file(extra, tmp_path / "ekstra.bin", key)


def test_key_file_permissions_and_repo_guard(tmp_path: Path) -> None:
    key_path = tmp_path / "sc02.key"
    created = create_key_file(key_path)
    assert created == key_path.resolve()
    assert (key_path.stat().st_mode & 0o777) == 0o600
    assert len(load_sc02_key(key_path)) == 32

    with pytest.raises(Sc02Error, match="sudah ada"):
        create_key_file(key_path)

    inside_repo = Path(__file__).resolve().parents[1] / "sc02-test.key"
    with pytest.raises(Sc02Error, match="di luar repo"):
        create_key_file(inside_repo)

    source = tmp_path / "sumber.bin"
    source.write_bytes(b"sintetis")
    inside_output = Path(__file__).resolve().parents[1] / "var" / "sc02-test.cgv"
    with pytest.raises(Sc02Error, match="di luar repo"):
        encrypt_file(source, inside_output, generate_key())


def test_cli_keygen_encrypt_decrypt_roundtrip(tmp_path: Path) -> None:
    key_path = tmp_path / "kunci.key"
    assert main(["keygen", "--key-file", str(key_path)]) == 0
    assert (key_path.stat().st_mode & 0o777) == 0o600

    source = tmp_path / "contoh.ts"
    source.write_bytes(b"video-sintetis" * 100)
    encrypted = tmp_path / "contoh.cgv"
    decrypted = tmp_path / "keluaran.ts"
    assert (
        main(
            [
                "encrypt-file",
                "--in",
                str(source),
                "--out",
                str(encrypted),
                "--key-file",
                str(key_path),
            ]
        )
        == 0
    )
    assert (
        main(
            [
                "decrypt-file",
                "--in",
                str(encrypted),
                "--out",
                str(decrypted),
                "--key-file",
                str(key_path),
            ]
        )
        == 0
    )
    assert decrypted.read_bytes() == source.read_bytes()


def test_build_record_command_drops_audio_and_uses_mpegts() -> None:
    command = build_record_command(
        "rtsp://user:pw@192.0.2.10:554/stream1",
        duration_s=5,
    )
    assert command[0] == "ffmpeg"
    assert command[command.index("-rtsp_transport") + 1] == "tcp"
    assert command[command.index("-map") + 1] == "0:v:0"
    assert command[command.index("-c:v") + 1] == "copy"
    assert command[command.index("-f") + 1] == "mpegts"
    assert command[command.index("-t") + 1] == "5.000"
    assert "-an" in command
    assert command[-1] == "pipe:1"


def test_resolve_rtsp_source_hides_secret_from_errors() -> None:
    secret_url = "rtsp://rahasia:palsu@kamera.contoh:554/stream1?token=xyz"
    resolved = resolve_rtsp_source(
        "env:CLASSGATE_TEST_RTSP",
        environ={"CLASSGATE_TEST_RTSP": secret_url},
    )
    assert resolved == secret_url

    with pytest.raises(Sc02Error, match="belum diisi") as missing:
        resolve_rtsp_source("env:CLASSGATE_TEST_RTSP", environ={})
    assert "rahasia" not in str(missing.value)

    with pytest.raises(Sc02Error, match="rtsp") as invalid:
        resolve_rtsp_source(
            "env:CLASSGATE_TEST_RTSP",
            environ={"CLASSGATE_TEST_RTSP": "http://rahasia:palsu@kamera.contoh/stream"},
        )
    assert "rahasia" not in str(invalid.value)
    assert "palsu" not in str(invalid.value)


def test_record_rtsp_encrypted_writes_manifest_and_redacts_stderr(tmp_path: Path) -> None:
    key = generate_key()
    secret_url = "rtsp://rahasia:palsu@kamera.contoh:554/stream1?token=xyz"
    video_bytes = b"mpegts-sintetis" * 200
    captured: dict[str, Any] = {}

    def fake_spawn(command: list[str], **kwargs: Any) -> FakeProcess:
        captured["command"] = command
        captured["kwargs"] = kwargs
        return FakeProcess(
            video_bytes,
            stderr=(f"error membuka {secret_url} dan tcp://kamera.contoh:554?timeout=0\n").encode(),
        )

    out = tmp_path / "sesi-01.cgv"
    result = record_rtsp_encrypted(
        "env:CLASSGATE_TEST_RTSP",
        out,
        key,
        chunk_bytes=64,
        catatan="sesi sintetis; R01-R15",
        environ={"CLASSGATE_TEST_RTSP": secret_url},
        spawn=fake_spawn,
    )
    assert result.ok
    assert result.plaintext_bytes == len(video_bytes)
    assert result.path == out.resolve()
    assert captured["command"][-1] == "pipe:1"
    assert "-an" in captured["command"]
    assert result.stderr
    for forbidden in ("rahasia", "palsu", "kamera.contoh", "token=xyz"):
        assert forbidden not in result.stderr

    decrypted = tmp_path / "sesi-01.ts"
    decrypt_file(out, decrypted, key)
    assert decrypted.read_bytes() == video_bytes

    manifest = json.loads((tmp_path / "sesi-01.cgv.json").read_text(encoding="utf-8"))
    assert manifest["versi"] == 1
    assert manifest["sumber"] == "rtsp://<disamarkan>"
    assert manifest["format"] == "mpegts"
    assert manifest["mulai"].endswith("+07:00")
    assert manifest["selesai"].endswith("+07:00")
    assert manifest["verifikasi_manusia"] == "belum"
    manifest_text = json.dumps(manifest)
    for forbidden in ("rahasia", "palsu", "kamera.contoh", "token=xyz"):
        assert forbidden not in manifest_text


def test_record_rtsp_failure_is_sanitized_and_leaves_no_file(tmp_path: Path) -> None:
    key = generate_key()
    secret_url = "rtsp://rahasia:palsu@kamera.contoh:554/stream1?token=xyz"

    def failing_spawn(command: list[str], **kwargs: Any) -> FakeProcess:
        return FakeProcess(
            b"",
            stderr=f"gagal membuka {secret_url}\n".encode(),
            returncode=1,
        )

    out = tmp_path / "gagal.cgv"
    with pytest.raises(Sc02Error, match="tidak menghasilkan data video") as captured:
        record_rtsp_encrypted(
            "env:CLASSGATE_TEST_RTSP",
            out,
            key,
            environ={"CLASSGATE_TEST_RTSP": secret_url},
            spawn=failing_spawn,
        )
    message = str(captured.value)
    assert "rtsp://<disamarkan>" in message
    for forbidden in ("rahasia", "palsu", "kamera.contoh", "token=xyz"):
        assert forbidden not in message
    assert not out.exists()
    assert not (tmp_path / "gagal.cgv.json").exists()
    assert list(tmp_path.iterdir()) == []


def test_record_rtsp_nonzero_exit_with_data_marks_not_ok(tmp_path: Path) -> None:
    key = generate_key()
    out = tmp_path / "sebagian.cgv"

    def partial_spawn(command: list[str], **kwargs: Any) -> FakeProcess:
        return FakeProcess(b"data-sebagian", returncode=1)

    result = record_rtsp_encrypted(
        "rtsp://192.0.2.10:554/stream1",
        out,
        key,
        spawn=partial_spawn,
    )
    assert not result.ok
    assert result.path.exists()
    assert result.returncode == 1
    assert result.stderr == ""
    decrypted = tmp_path / "sebagian.ts"
    decrypt_file(out, decrypted, key)
    assert decrypted.read_bytes() == b"data-sebagian"
