"""Kamera RTSP tiruan untuk uji lab: H.264 lewat TCP, bisa dimacetkan.

Gambarnya pola uji sintetis dari ffmpeg; tidak ada citra orang.
"""

from __future__ import annotations

import base64
import contextlib
import re
import socket
import struct
import subprocess
import threading
import time
from pathlib import Path

FPS = 15


def make_h264(path: Path, ffmpeg: str = "ffmpeg") -> Path:
    """Buat aliran uji 640x360 dengan SPS/PPS di tiap keyframe."""

    command = [ffmpeg, "-loglevel", "error", "-y", "-f", "lavfi"]
    command += ["-i", f"testsrc2=size=640x360:rate={FPS}", "-t", "10", "-c:v", "libx264"]
    command += ["-profile:v", "baseline", "-g", str(FPS), "-bf", "0", "-pix_fmt", "yuv420p"]
    command += ["-x264-params", "slices=1:repeat-headers=1", str(path)]
    subprocess.run(command, check=True, timeout=60)
    return path


class FakeCamera:
    """Terima banyak pembaca; ``frozen`` menghentikan video dan jawaban RTSP."""

    def __init__(self, stream: Path) -> None:
        units = [u.rstrip(b"\0") for u in re.split(b"\0\0\0?\1", stream.read_bytes()) if u]
        self._parameters = [next(u for u in units if u[0] & 31 == kind) for kind in (7, 8)]
        self._frames: list[list[bytes]] = []
        current: list[bytes] = []
        for unit in units:
            current.append(unit)
            if unit[0] & 31 in (1, 5):
                self._frames.append(current)
                current = []
        self.frozen = threading.Event()
        self._server = socket.create_server(("127.0.0.1", 0))
        self.port = int(self._server.getsockname()[1])
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self) -> None:
        self._server.close()

    def _accept(self) -> None:
        while True:
            try:
                client, _ = self._server.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _reply(self, method: str) -> tuple[str, bytes]:
        if method == "DESCRIBE":
            sets = ",".join(base64.b64encode(item).decode() for item in self._parameters)
            body = (
                "v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\ns=uji\r\nc=IN IP4 0.0.0.0\r\nt=0 0\r\n"
                "m=video 0 RTP/AVP 96\r\na=rtpmap:96 H264/90000\r\n"
                f"a=fmtp:96 packetization-mode=1;sprop-parameter-sets={sets}\r\n"
                "a=control:track1\r\n"
            ).encode()
            return f"Content-Type: application/sdp\r\nContent-Length: {len(body)}\r\n", body
        if method == "OPTIONS":
            return "Public: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN\r\n", b""
        if method == "SETUP":
            return "Session: 1\r\nTransport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n", b""
        return "Session: 1\r\n", b""

    def _serve(self, client: socket.socket) -> None:
        stop, lock, buffer = threading.Event(), threading.Lock(), b""
        with contextlib.suppress(OSError):
            while data := client.recv(65536):
                buffer += data
                while buffer:
                    if buffer[:1] == b"$":
                        size = 4 + int.from_bytes(buffer[2:4], "big")
                        if len(buffer) < max(size, 4):
                            break
                        buffer = buffer[size:]
                        continue
                    head, mark, rest = buffer.partition(b"\r\n\r\n")
                    if not mark:
                        break
                    buffer, text = rest, head.decode("latin1")
                    while self.frozen.is_set():
                        time.sleep(0.05)
                    method = text.split(" ")[0]
                    found = re.search(r"CSeq:\s*(\d+)", text, re.I)
                    headers, body = self._reply(method)
                    sequence = found.group(1) if found else "0"
                    answer = f"RTSP/1.0 200 OK\r\nCSeq: {sequence}\r\n{headers}\r\n".encode()
                    with lock:
                        client.sendall(answer + body)
                    if method == "PLAY":
                        threading.Thread(
                            target=self._send, args=(client, stop, lock), daemon=True
                        ).start()
        stop.set()
        client.close()

    @staticmethod
    def _packets(unit: bytes, limit: int = 1300) -> list[bytes]:
        if len(unit) <= limit:
            return [unit]
        chunks = [unit[i : i + limit] for i in range(1, len(unit), limit)]
        last = len(chunks) - 1
        return [
            bytes(
                [
                    (unit[0] & 0x60) | 28,
                    (0x80 if i == 0 else 0) | (0x40 if i == last else 0) | (unit[0] & 31),
                ]
            )
            + chunk
            for i, chunk in enumerate(chunks)
        ]

    def _send(self, client: socket.socket, stop: threading.Event, lock: threading.Lock) -> None:
        sequence, started, index = 0, time.monotonic(), 0
        while not stop.is_set():
            time.sleep(max(0.0, started + index / FPS - time.monotonic()))
            if not self.frozen.is_set():
                payloads = [
                    packet
                    for unit in self._frames[index % len(self._frames)]
                    for packet in self._packets(unit)
                ]
                out = b""
                for position, payload in enumerate(payloads):
                    marker = 0x80 if position == len(payloads) - 1 else 0
                    stamp = (index * 90000 // FPS) & 0xFFFFFFFF
                    header = struct.pack(">BBHII", 0x80, 96 | marker, sequence & 0xFFFF, stamp, 7)
                    out += b"$\0" + struct.pack(">H", 12 + len(payload)) + header + payload
                    sequence += 1
                try:
                    with lock:
                        client.sendall(out)
                except OSError:
                    return
            index += 1
