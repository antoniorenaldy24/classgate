# Kontrak antar-modul

Folder ini milik bersama. Kontrak v1 disusun pada tugas **J-01**; perubahannya wajib melalui PR berlabel `contract-change` dan persetujuan ketiga anggota tim. Jangan mengubah kontrak dari tugas lain.

Berkas kontrak v1:

- `enums.yaml` — enum SSOT §8.1.
- `event.schema.json` — amplop dan payload per jenis event, SSOT §8.2 dan §8.4.
- `config.schema.json` — respons konfigurasi node, SSOT §8.7.
- `sync.openapi.yaml` — API node–hub, SSOT §8.6.
- `led.md` — API ESP32, SSOT §8.9.
- `hub.openapi.json` — salinan OpenAPI hub, SSOT §8.8.
- `fixtures/hash_vectors.json` — vektor tetap hash dan tanda tangan, SSOT §8.3.
- `fixtures/events/` — contoh valid dan tidak valid per jenis event, TASKS J-01.
- `fixtures/roster.json`, `fixtures/guru.json`, `fixtures/jadwal.json` — data fiktif J-03.
- `fixtures/impor/` — CSV impor data induk dan jadwal J-03.
- `fixtures/scenarios/` — event emas dan expected J-03.

Kontrak v1 dibekukan pada akhir M0 dan diberi tag `contracts-v1` setelah merge. Setelah itu perubahan kontrak hanya lewat ADR dan PR `contract-change` dengan persetujuan ketiga anggota tim.
