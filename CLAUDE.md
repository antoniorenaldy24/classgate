# Aturan untuk AI agent di repo ClassGate

Berlaku untuk semua AI agent (Claude Code, Codex, Cursor, Copilot, dll.) yang dipakai anggota tim. `CLAUDE.md` adalah salinan file ini.

> **Repo ini publik.** Apa pun yang di-commit, ditulis di PR, issue, atau komentar bisa dibaca siapa saja dan disalin selamanya. Daftar yang dilarang: SSOT §16.1.

## Sebelum mulai

1. Baca `SSOT.md` (minimal §3 Invarian, §8 Kontrak, dan bagian yang dirujuk tugas) dan kartu tugas di `TASKS.md`.
2. Kerjakan **tepat satu ID tugas** yang diberikan manusia (mis. `SC-07`). Bila tugas tidak disebut, tanyakan.
3. Pastikan semua tugas di kolom "Bergantung" sudah ada di `develop`, atau gunakan implementasi palsu (fake) dari `interfaces.py`.
4. Buat cabang dari `develop`: `<lab>/<ID>-<slug>`, contoh `st/ST-05-sync-client`.

## Trello

- Bila MCP Trello tersedia, ikuti [docs/runbooks/trello-agent.md](docs/runbooks/trello-agent.md) dan [docs/prompts/trello-agent.md](docs/prompts/trello-agent.md).
- Saat mulai mengerjakan satu ID tugas, pindahkan kartu `[ID]` ke **In Progress**. Saat PR dibuka, pindahkan ke **Review**. Setelah PR di-merge ke `develop`, pindahkan ke **Done**.
- Jangan memindahkan ke **Done** sebelum merge, jangan memindahkan kartu orang lain tanpa izin, dan jangan mengubah isi kartu tanpa diminta.
- Jika MCP Trello tidak tersedia atau status tidak jelas, jangan menebak; minta manusia memindahkan kartu.

## Selama bekerja

- Ubah file **hanya** di path milik tugas (lihat SSOT §2 dan §16.2). Butuh mengubah path lain? Berhenti dan laporkan ke manusia.
- **Jangan** mengubah `contracts/`, `SSOT.md`, `.github/`, atau teknologi di SSOT §6 kecuali tugasnya berlabel `contract-change`.
- Jangan pernah melanggar invarian SSOT §3. Yang paling sering terlanggar:
  - INV-01: jangan menulis citra/crop wajah ke disk (termasuk untuk debug).
  - INV-07/08: jangan menambah jalur yang mengirim WhatsApp selain lewat PNC, dan jangan melepas HOLD karena waktu.
  - INV-11: setiap endpoint baru wajib memakai dependensi RBAC.
  - INV-13: jangan menulis rahasia, nomor telepon asli, nama siswa asli, atau isi `.env` ke kode, uji, log, atau prompt.
- Pakai fungsi dari `shared/classgate_common` untuk hash, tanda tangan, enkripsi, enum, dan waktu. Jangan menulis ulang.
- Setiap perilaku baru disertai uji otomatis. Uji memakai data fiktif dari `contracts/fixtures/`.
- Ikuti gaya: `ruff format`, tipe Python di antarmuka publik, docstring singkat bahasa Indonesia atau Inggris (konsisten per modul).
- Teks yang tampil ke pengguna memakai istilah SSOT §9.10 dan bebas kata menghakimi (INV-15).

## Sebelum membuka PR

1. Jalankan `make check` sampai hijau. Jangan mematikan aturan lint atau melewati uji agar hijau.
2. Isi `.github/pull_request_template.md` lengkap: ID tugas, kriteria terima yang dicentang, perintah demo yang bisa dijalankan validator, invarian yang relevan.
3. Judul PR: `[<ID>] <ringkasan>`. Ukuran ≤ ±400 baris perubahan; lebih besar → pecah.
4. Buka PR ke `develop`, **bukan** `main`.

## Yang tidak boleh dilakukan agent

- Merge PR, menyetujui PR, push ke `main`/`develop`, force push ke cabang orang lain.
- Mengubah pengaturan repo, CI wajib, atau `CODEOWNERS`.
- Menghapus atau melemahkan uji milik tugas lain.
- Mengunduh model/berkas dari sumber yang tidak tercantum di `models/manifest.yaml`.
- Menebak nilai ambang. Nilai berasal dari SSOT §13 atau hasil kalibrasi (SC-12).

## Jika SSOT tampak salah atau kurang

Jangan menyimpang diam-diam. Tulis catatan di deskripsi PR bagian "Temuan untuk SSOT", atau minta manusia membuka tugas `contract-change`.
