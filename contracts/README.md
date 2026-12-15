# Kontrak antar-modul

Folder ini milik bersama. Isi kontrak v1 belum dibuat; pembuatannya adalah tugas **J-01** melalui PR berlabel `contract-change` dan persetujuan ketiga anggota tim. Jangan mengisi berkas kontrak dari tugas lain.

Berkas yang akan dibuat oleh J-01:

- `enums.yaml` — enum SSOT §8.1.
- `event.schema.json` — amplop dan payload per jenis event, SSOT §8.2 dan §8.4.
- `config.schema.json` — respons konfigurasi node, SSOT §8.7.
- `sync.openapi.yaml` — API node–hub, SSOT §8.6.
- `led.md` — API ESP32, SSOT §8.9.
- `hub.openapi.json` — salinan OpenAPI hub, SSOT §8.8.
- `fixtures/hash_vectors.json` — vektor tetap hash dan tanda tangan, SSOT §8.3.
- `fixtures/events/` — contoh valid dan tidak valid per jenis event, TASKS J-01.

Kontrak v1 dibekukan pada akhir M0. Setelah itu perubahan kontrak hanya lewat ADR dan PR `contract-change` dengan persetujuan ketiga anggota tim.
