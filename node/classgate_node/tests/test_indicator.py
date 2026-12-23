"""Uji IndicatorDriver ST-10 terhadap server HTTP lokal."""

from __future__ import annotations

import json
import socket
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from classgate_node.indicator import IndicatorDriver, NullIndicator, build_indicator

TOKEN = "token-uji"


class Lamp:
    """ESP32 palsu: balas 204 bila token benar, 403 bila salah."""

    def __init__(self) -> None:
        self.received: list[dict[str, object]] = []
        lamp = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                ok = self.path == "/led" and body["t"] == TOKEN
                if ok:
                    lamp.received.append(body)
                self.send_response(204 if ok else 403)
                self.end_headers()

            def log_message(self, *_: object) -> None: ...

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def lamp() -> Iterator[Lamp]:
    item = Lamp()
    yield item
    item.server.shutdown()
    item.server.server_close()


def wait_for(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline, "batas tunggu habis"
        time.sleep(0.01)


def test_sends_contract_body(lamp: Lamp) -> None:
    driver = IndicatorDriver(lamp.url, TOKEN)
    driver.show("G")
    wait_for(lambda: driver.sent == 1)
    driver.close()
    assert lamp.received == [{"c": "G", "ms": 1500, "t": TOKEN}]
    assert driver.errors == 0


def test_wrong_token_and_bad_input_count_as_errors(lamp: Lamp) -> None:
    driver = IndicatorDriver(lamp.url, "salah")
    driver.show("G")
    wait_for(lambda: driver.errors == 1)
    driver.show("B")
    driver.show("G", 0)
    driver.close()
    assert (driver.errors, driver.sent, lamp.received) == (3, 0, [])


def test_hanging_lamp_never_blocks_caller() -> None:
    """ESP32 menerima koneksi tetapi diam: show tetap seketika, galat naik."""

    with socket.create_server(("127.0.0.1", 0)) as silent:
        driver = IndicatorDriver(f"http://127.0.0.1:{silent.getsockname()[1]}", TOKEN)
        started = time.perf_counter()
        for _ in range(1000):
            driver.show("G")
        elapsed = time.perf_counter() - started
        wait_for(lambda: driver.errors >= 1)
        driver.close()
    assert elapsed < 0.25
    assert driver.sent == 0


def test_recovers_after_unplugged(lamp: Lamp) -> None:
    driver = IndicatorDriver(lamp.url, TOKEN)
    port, driver._port = driver._port, 1
    driver.show("Y")
    wait_for(lambda: driver.errors == 1)
    driver._port = port
    driver.show("R", 500)
    wait_for(lambda: driver.sent == 1)
    driver.close()
    assert lamp.received[0]["c"] == "R"


def test_build() -> None:
    assert isinstance(build_indicator("", None), NullIndicator)
    build_indicator(None, None).show("G")
    with pytest.raises(ValueError, match="token"):
        build_indicator("http://192.0.2.1", "")
    with pytest.raises(ValueError, match="http"):
        build_indicator("ftp://192.0.2.1", TOKEN)
