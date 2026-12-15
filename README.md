# ClassGate

ClassGate mencatat kehadiran siswa **per sesi pelajaran** secara pasif: kamera di pintu kelas menangkap wajah siswa yang berjalan masuk, **node** (VM di PC ruang TU) mengenali wajah secara lokal, lalu mengirim **event kehadiran bertanda tangan** ke **hub**.

Hub adalah sumber kebenaran: hub menurunkan status kehadiran, menerima verifikasi guru, memproses izin, membuka kasus integritas (**AIG**), memutuskan notifikasi WhatsApp ke wali murid (**PNC**), dan menghitung sinyal dukungan dini (**ESS**). Repositori ini adalah monorepo untuk implementasi C400 dan pengujian C500 pada satu kelas percontohan.

## Tim dan kepemilikan

| Lab | Anggota | GitHub | Kepemilikan utama |
|---|---|---|---|
| SC | Hersanda Muhammad Alfarizi | [@farisalfarizi001](https://github.com/farisalfarizi001) | Visi, PAD, PQT, kalibrasi, ESS |
| ST | Mohammad Rahman Hakim | [@hajeyyyyy](https://github.com/hajeyyyyy) | Shared, sinkronisasi, keamanan, infrastruktur |
| RPL | Renaldy Antonio | [@antoniorenaldy24](https://github.com/antoniorenaldy24) | Backend hub, UI, kualitas |

Folder `contracts/` dan [SSOT.md](SSOT.md) dimiliki bersama. Aturan CODEOWNERS ada di [.github/CODEOWNERS](.github/CODEOWNERS).

## Mulai cepat

Prasyarat: Git, [uv](https://docs.astral.sh/uv/getting-started/installation/), GNU Make, dan Go untuk hook gitleaks di pre-commit. Di Windows, gunakan **WSL2 Ubuntu** agar lingkungan lokal sama dengan CI.

```bash
git clone https://github.com/antoniorenaldy24/classgate.git
cd classgate
make setup
make check
```

`make setup` memasang dependensi workspace dan hook pre-commit. `make check` menjalankan lint, pemeriksaan format, mypy strict untuk `shared`, pytest, dan validasi kontrak. Hook pre-commit juga menjalankan gitleaks.

## Struktur singkat

- `shared/` — paket `classgate-common` untuk node dan hub.
- `node/` — node edge, termasuk visi, penyimpanan, sinkronisasi, dan fallback.
- `hub/` — API, layanan, model data, dan migrasi hub.
- `contracts/` — kontrak antar-modul; isi kontrak v1 dibuat pada J-01.
- `infra/`, `tools/`, `firmware/`, `tests/` — infrastruktur dan alat bantu.
- `docs/` — ADR, runbook, laporan C500, dan dokumen lab.
- `models/` — registri model; model tidak di-commit.

## Rujukan

- [SSOT.md](SSOT.md) — spesifikasi tunggal ClassGate.
- [TASKS.md](TASKS.md) — daftar tugas berkode.
- [AGENTS.md](AGENTS.md) — aturan untuk AI agent.
- [CONTRIBUTING.md](CONTRIBUTING.md) — alur kerja harian.
- [Panduan Trello MCP](docs/runbooks/trello-agent.md) — menghubungkan AI agent ke board ClassGate.

Repositori ini **publik**. File `LICENSE` belum ditetapkan; tanpa lisensi, orang lain hanya boleh melihat dan tidak boleh memakai ulang kode. Jangan pernah menaruh rahasia, kredensial, data siswa asli, atau nomor telepon asli di Git, PR, issue, maupun prompt AI agent.
