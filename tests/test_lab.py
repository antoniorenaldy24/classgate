"""Uji konfigurasi relay lab J-06 tanpa kamera atau kredensial asli."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from tools.lab import (
    AVFOUNDATION_FRAMERATE,
    AVFOUNDATION_VIDEO_SIZE,
    C100_INPUT_TIMEOUT_US,
    RTSP_PACKET_SIZE,
    SOURCE_C100,
    SOURCE_WEBCAM,
    LabConfigError,
    build_ffmpeg_command,
    build_mediamtx_config,
    describe_config,
    lab_config_from_env,
    load_lab_config,
    merge_env,
    parse_env_file,
    public_rtsp_url,
    redact_text,
    resolve_binary,
    sanitize_rtsp_url,
)
from tools.lab.__main__ import main

SECRET_CAMERA_URL = "rtsp://rahasia:palsu@kamera.contoh:554/stream1?token=xyz"


def test_parse_env_file_handles_comments_quotes_and_export() -> None:
    parsed = parse_env_file(
        "\n".join(
            [
                "# komentar",
                "LAB_SOURCE=webcam",
                "export LAB_WEBCAM_DEVICE='1'",
                'LAB_RTSP_PATH="live"',
                "LAB_RTSP_HOST=127.0.0.1 # lokal",
                "",
            ]
        )
    )
    assert parsed == {
        "LAB_SOURCE": "webcam",
        "LAB_WEBCAM_DEVICE": "1",
        "LAB_RTSP_PATH": "live",
        "LAB_RTSP_HOST": "127.0.0.1",
    }


def test_webcam_defaults_by_platform_and_device_override() -> None:
    darwin = lab_config_from_env({"LAB_SOURCE": "webcam"}, system="darwin")
    assert darwin.source == SOURCE_WEBCAM
    assert (darwin.webcam_format, darwin.webcam_device) == ("avfoundation", "0")
    linux = lab_config_from_env(
        {"LAB_SOURCE": "webcam", "LAB_WEBCAM_DEVICE": "/dev/video2"},
        system="linux",
    )
    assert (linux.webcam_format, linux.webcam_device) == ("v4l2", "/dev/video2")


def test_unknown_platform_webcam_is_rejected() -> None:
    with pytest.raises(LabConfigError, match="webcam"):
        lab_config_from_env({"LAB_SOURCE": "webcam"}, system="plan9")


def test_source_switch_only_by_env_file(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("LAB_SOURCE=webcam\n", encoding="utf-8")
    webcam = load_lab_config(env_file, environ={}, system="darwin")
    assert webcam.source == SOURCE_WEBCAM

    env_file.write_text(
        f"LAB_SOURCE=c100\nLAB_CAMERA_RTSP_URL={SECRET_CAMERA_URL}\n",
        encoding="utf-8",
    )
    camera = load_lab_config(env_file, environ={}, system="darwin")
    assert camera.source == SOURCE_C100
    assert public_rtsp_url(camera) == "rtsp://127.0.0.1:8554/live"


def test_environment_overrides_env_file(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("LAB_SOURCE=webcam\n", encoding="utf-8")
    merged = merge_env(
        env_file, environ={"LAB_SOURCE": "c100", "CAMERA_RTSP_URL": SECRET_CAMERA_URL}
    )
    config = lab_config_from_env(merged, system="darwin")
    assert config.source == SOURCE_C100
    assert config.camera_url == SECRET_CAMERA_URL


@pytest.mark.parametrize(
    ("env", "match"),
    [
        ({}, "LAB_SOURCE"),
        ({"LAB_SOURCE": "lain"}, "LAB_SOURCE"),
        ({"LAB_SOURCE": "c100"}, "LAB_CAMERA_RTSP_URL"),
        ({"LAB_SOURCE": "c100", "LAB_CAMERA_RTSP_URL": "http://kamera"}, "rtsp"),
        ({"LAB_SOURCE": "webcam", "LAB_RTSP_PORT": "0"}, "LAB_RTSP_PORT"),
        ({"LAB_SOURCE": "webcam", "LAB_RTSP_PATH": "../bocor"}, "LAB_RTSP_PATH"),
        ({"LAB_SOURCE": "webcam", "LAB_RTSP_HOST": "a b"}, "LAB_RTSP_HOST"),
    ],
)
def test_invalid_config_does_not_leak_secret(env: dict[str, str], match: str) -> None:
    bad = dict(env)
    if "LAB_CAMERA_RTSP_URL" in bad:
        bad["LAB_CAMERA_RTSP_URL"] = (
            f"http://rahasia:palsu@kamera.contoh/{bad['LAB_CAMERA_RTSP_URL']}"
        )
    with pytest.raises(LabConfigError, match=match) as captured:
        lab_config_from_env(bad, system="darwin")
    assert "rahasia" not in str(captured.value)
    assert "palsu" not in str(captured.value)


def test_invalid_camera_url_with_credentials_does_not_leak() -> None:
    with pytest.raises(LabConfigError) as captured:
        lab_config_from_env(
            {"LAB_SOURCE": "c100", "LAB_CAMERA_RTSP_URL": "http://rahasia:palsu@kamera.contoh"},
            system="darwin",
        )
    assert "rahasia" not in str(captured.value)
    assert "palsu" not in str(captured.value)


def test_camera_url_newline_is_rejected_without_leaking() -> None:
    with pytest.raises(LabConfigError) as captured:
        lab_config_from_env(
            {"LAB_SOURCE": "c100", "LAB_CAMERA_RTSP_URL": SECRET_CAMERA_URL + "\nlagi"},
            system="darwin",
        )
    assert "rahasia" not in str(captured.value)


def test_c100_ffmpeg_drops_audio_and_copies_video_from_camera() -> None:
    config = lab_config_from_env(
        {"LAB_SOURCE": "c100", "LAB_CAMERA_RTSP_URL": SECRET_CAMERA_URL},
        system="darwin",
    )
    command = build_ffmpeg_command(config, ffmpeg="/opt/ffmpeg")
    assert command[0] == "/opt/ffmpeg"
    assert "-an" in command
    assert command[command.index("-map") + 1] == "0:v:0"
    assert command[command.index("-c:v") + 1] == "copy"
    assert command[command.index("-timeout") + 1] == str(C100_INPUT_TIMEOUT_US)
    assert command.index("-timeout") < command.index("-i")
    assert command[command.index("-pkt_size") + 1] == str(RTSP_PACKET_SIZE)
    assert command.index("-pkt_size") == len(command) - 3
    assert SECRET_CAMERA_URL in command
    assert command[-1] == "rtsp://127.0.0.1:8554/live"


def test_webcam_ffmpeg_encodes_h264_without_audio() -> None:
    config = lab_config_from_env({"LAB_SOURCE": "webcam"}, system="linux")
    command = build_ffmpeg_command(config)
    assert command[command.index("-f") + 1] == "v4l2"
    assert command[command.index("-i") + 1] == "/dev/video0"
    assert command[command.index("-c:v") + 1] == "libx264"
    assert "-an" in command
    assert command[command.index("-pkt_size") + 1] == str(RTSP_PACKET_SIZE)
    assert "-timeout" not in command
    assert command[-1] == "rtsp://127.0.0.1:8554/live"
    assert "-framerate" not in command
    assert command[command.index("-g") + 1] == "30"


def test_darwin_webcam_sets_supported_framerate_and_size_before_input() -> None:
    config = lab_config_from_env({"LAB_SOURCE": "webcam"}, system="darwin")
    command = build_ffmpeg_command(config)
    assert command[command.index("-f") + 1] == "avfoundation"
    assert command[command.index("-framerate") + 1] == AVFOUNDATION_FRAMERATE
    assert command[command.index("-video_size") + 1] == AVFOUNDATION_VIDEO_SIZE
    assert command.index("-framerate") < command.index("-i")
    assert command.index("-video_size") < command.index("-i")
    assert command[command.index("-i") + 1] == "0"
    assert command[command.index("-c:v") + 1] == "libx264"
    assert "-an" in command


def test_mediamtx_config_and_summary_never_contain_credentials() -> None:
    config = lab_config_from_env(
        {
            "LAB_SOURCE": "c100",
            "LAB_CAMERA_RTSP_URL": SECRET_CAMERA_URL,
            "LAB_RTSP_PORT": "9554",
            "LAB_RTSP_PATH": "pintu",
            "LAB_RTSP_HOST": "192.0.2.10",
        },
        system="darwin",
    )
    mtx = build_mediamtx_config(config)
    summary = describe_config(config)
    rendered = repr(config)
    for text in (mtx, summary, rendered):
        assert "rahasia" not in text
        assert "palsu" not in text
        assert "token=xyz" not in text
    assert "rtspAddress: :9554" in mtx
    assert "rtspTransports: [tcp]" in mtx
    assert "protocols:" not in mtx
    assert "srt: no" in mtx
    assert "moq: no" in mtx
    assert "ui: no" in mtx
    assert "playback: no" in mtx
    assert "  pintu: {}" in mtx
    assert "url_node: rtsp://192.0.2.10:9554/pintu" in summary
    assert "kamera: rtsp://<disamarkan>" in summary
    assert "kamera.contoh" not in summary


def test_mediamtx_binary_accepts_generated_config(tmp_path: Path) -> None:
    binary = shutil.which("mediamtx")
    if binary is None:
        pytest.skip("binary mediamtx tidak terpasang")
    config = lab_config_from_env({"LAB_SOURCE": "webcam"}, system="darwin")
    path = tmp_path / "mediamtx.yml"
    path.write_text(build_mediamtx_config(config), encoding="utf-8")
    result = subprocess.run(
        [binary, "--validate-conf", str(path)],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_sanitize_and_redact_url() -> None:
    assert sanitize_rtsp_url(SECRET_CAMERA_URL) == "rtsp://<disamarkan>"
    text = redact_text(
        f"gagal membuka {SECRET_CAMERA_URL} dan rtsp://user:pw@lain.local/stream",
        secrets=(SECRET_CAMERA_URL,),
    )
    for forbidden in ("rahasia", "palsu", "user:pw", "kamera.contoh", "lain.local"):
        assert forbidden not in text
    assert text.count("rtsp://<disamarkan>") == 2


def test_redact_text_hides_host_from_ffmpeg_tcp_error() -> None:
    text = redact_text(
        "\n".join(
            [
                "[tcp @ 0x1] Connection to tcp://kamera.contoh:554?timeout=0 failed: "
                "Operation timed out",
                "[tcp @ 0x2] Connection to tcp://[2001:db8::1]:554?timeout=0 failed",
                f"Error opening input file {SECRET_CAMERA_URL}.",
            ]
        ),
        secrets=(SECRET_CAMERA_URL,),
    )
    for forbidden in (
        "kamera.contoh",
        "2001:db8",
        "rahasia",
        "palsu",
        "token=xyz",
    ):
        assert forbidden not in text
    assert "tcp://<disamarkan>" in text
    assert "rtsp://<disamarkan>" in text


def test_resolve_binary_uses_override_or_reports_missing() -> None:
    assert (
        resolve_binary(
            {"LAB_FFMPEG_BIN": "/opt/ffmpeg"},
            "LAB_FFMPEG_BIN",
            "ffmpeg",
            which=lambda name: "/resolved/ffmpeg" if name == "/opt/ffmpeg" else None,
        )
        == "/resolved/ffmpeg"
    )
    with pytest.raises(LabConfigError, match="mediamtx"):
        resolve_binary({}, "LAB_MEDIAMTX_BIN", "mediamtx", which=lambda _name: None)


def test_cli_check_prints_sanitized_config(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        f"LAB_SOURCE=c100\nLAB_CAMERA_RTSP_URL={SECRET_CAMERA_URL}\n",
        encoding="utf-8",
    )
    code = main(
        ["--check", "--env-file", str(env_file)],
        environ={},
        system="darwin",
        which=lambda name: f"/tool/{name}",
    )
    output = capsys.readouterr()
    assert code == 0
    assert "sumber: c100" in output.out
    assert "url_node: rtsp://127.0.0.1:8554/live" in output.out
    combined = output.out + output.err
    assert "rahasia" not in combined
    assert "palsu" not in combined
    assert "token=xyz" not in combined
