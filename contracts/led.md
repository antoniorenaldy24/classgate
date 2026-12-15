# API ESP32 indikator

Kontrak endpoint perangkat ESP32 untuk lampu indikator (SSOT §8.9).

## `POST /led`

Permintaan:

```http
POST http://<esp32>/led
Content-Type: application/json

{"c": "G", "ms": 1500, "t": "<token>"}
```

- `c`: `G` (cocok), `Y` (kualitas kurang/T1), atau `R` (PAD gagal).
- `ms`: durasi lampu dalam milidetik; default 1500.
- `t`: token bersama perangkat.
- Respons: `204 No Content`.
- Batas waktu: 300 ms. Galat diabaikan dan dicatat sebagai metrik; tidak pernah menghentikan pipeline.

Wajah tak dikenal tidak menyalakan lampu.

## `GET /health`

Respons `200 OK`:

```json
{"ok": true, "rssi": -60}
```
