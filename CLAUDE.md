# Aturan kerja AI agent di repo ClassGate

Berlaku untuk semua AI agent (Claude Code, Codex, Cursor, Copilot, dll.) yang dipakai anggota tim. `CLAUDE.md` adalah salinan file ini.

> **Repo ini publik.** Jangan pernah meng-commit rahasia, kredensial, data siswa/guru asli, atau berkas rekaman wajah. Daftar lengkap: SSOT §16.1.

## Alur cepat

1. Baca bagian `SSOT.md` dan `TASKS.md` yang relevan. Tidak perlu menunggu semua dependensi selesai; gunakan `interfaces.py` atau implementasi palsu.
2. Bekerja langsung di `develop` atau cabang pendek. **Tidak ada kewajiban PR, review, validator, label `contract-change`, atau persetujuan siapa pun.** Commit dan push ke `develop` supaya rekan bisa langsung melanjutkan.
3. Boleh mengerjakan beberapa perubahan terkait sekaligus. Cantumkan ID tugas di judul commit jika ada.
4. Agent boleh membuat commit, push ke `develop`, dan merge `develop` ke `main` bila diminta manusia. PR tetap boleh dipakai bila membantu, tetapi tidak wajib; agent boleh merge PR atas permintaan manusia.
5. Jangan force-push `main`/`develop`, jangan menghapus atau menimpa kerja orang lain tanpa koordinasi.
6. `contracts/`, `SSOT.md`, dan `.github/` boleh diubah langsung. Beri tahu perubahan yang berdampak luas lewat commit atau Trello; naikkan versi untuk perubahan kontrak yang memecah bentuk data.

## Yang tetap penting

- Invarian SSOT §3 tetap berlaku. Yang paling sering terlanggar:
  - INV-01: jangan menulis citra/crop wajah ke disk, termasuk untuk debug.
  - INV-07/08: jangan menambah jalur kirim WhatsApp selain PNC, dan jangan melepas HOLD karena waktu.
  - INV-11: setiap endpoint baru memakai dependensi RBAC.
  - INV-13: jangan menulis rahasia, nomor telepon asli, nama siswa asli, atau isi `.env` ke kode, uji, log, atau prompt.
- Pakai `shared/classgate_common` untuk hash, tanda tangan, enkripsi, enum, dan waktu; jangan menulis implementasi kedua.
- Tambahkan atau perbarui tes untuk perilaku yang berubah, memakai data fiktif dari `contracts/fixtures/`. Jangan menghapus atau melemahkan tes yang masih relevan.
- Jalankan `make check` atau tes yang relevan sebelum commit bila memungkinkan. CI tetap berjalan sebagai sinyal; jangan matikan pemeriksaan agar hijau.
- Ikuti `ruff format`, tipe Python di antarmuka publik, dan istilah tampilan SSOT §9.10.
- Jangan menebak ambang; ambil dari SSOT §13 atau hasil kalibrasi. Jangan mengunduh model/berkas di luar `models/manifest.yaml`.

## Trello

- Board: **ClassGate**. List: `Task`, `In Progress`, `Review`, `Done`.
- Pindahkan kartu yang kamu kerjakan ke `In Progress`. `Review` opsional. Pindahkan ke `Done` setelah perubahan ada di `develop`, tanpa harus menunggu PR.
- Sebelum `Done`, tambahkan komentar bukti (commit dan hasil tes) serta lampirkan tangkapan layar terminal atau file log. Jika bukti tidak bisa dilampirkan, biarkan kartu di `Review` dan berikan teks bukti kepada manusia.
- Jangan menulis klaim "verifikasi manusia"; itu hanya diisi pemilik task. Prompt SC/ST siap pakai ada di `docs/prompts/task-packets/`.
- Jangan mengubah deskripsi, checklist, label, atau anggota kartu tanpa diminta. Jangan mengarsipkan kartu tanpa izin.

## Jika SSOT tampak salah

Perbaiki langsung di `develop` atau tanyakan. Tidak perlu menunggu label `contract-change` atau persetujuan tiga orang.
