# Berkontribusi

Repo ini publik dan dikerjakan tiga lab: SC, ST, dan RPL. Baca [SSOT.md](SSOT.md) minimal §3 (invarian) dan §16 (alur kerja), lalu [AGENTS.md](AGENTS.md) bila memakai AI agent.

## Alur harian

1. Ambil satu kartu Trello dengan satu ID tugas, lalu pindahkan ke **In Progress**.
2. Perbarui `develop`, lalu buat cabang dari `develop`: `<lab>/<ID>-<slug>`, contoh `sc/SC-07-quality-gate`.
3. Kerjakan hanya path milik tugas tersebut. Butuh mengubah path lain? Hentikan dan laporkan.
4. Jalankan `make check` sampai hijau. Jangan mematikan aturan lint atau melewati uji agar hijau.
5. Buka PR ke `develop`, **bukan** `main`, dan isi template PR lengkap: ID tugas, kriteria terima, perintah demo, invarian yang relevan.
6. Tunggu validator yang ditentukan CODEOWNERS. Merge memakai **squash**; judul commit squash sama dengan judul PR.

## Aturan commit dan PR

- Satu cabang dan satu PR untuk satu ID tugas; bila tugas besar, pecah menjadi PR kecil beralatan `a`, `b`, dan seterusnya.
- Judul PR: `[<ID>] <ringkasan>`, contoh `[SC-07] QualityGate`.
- Ukuran PR sekitar ≤ 400 baris perubahan; lebih besar berarti pecah.
- PR ke `develop`: 1 persetujuan Code Owner, CI hijau, percakapan selesai, cabang terbaru.
- PR rilis `develop` ke `main`: 2 persetujuan Code Owner dan checklist demo milestone.
- Merge hanya dari PR, memakai squash. Tidak ada push langsung ke `main` atau `develop`.
- PR yang menyentuh `contracts/`, `SSOT.md`, atau `.github/` wajib berlabel `contract-change`, disertai ADR di `docs/adr/`, dan persetujuan ketiga anggota tim.
- Kecuali tugasnya berlabel `contract-change`, jangan mengubah `contracts/`, `SSOT.md`, `.github/`, atau teknologi yang dikunci SSOT §6.
- Perilaku baru wajib disertai uji otomatis. Uji memakai data fiktif dari `contracts/fixtures/`.
- Jangan merge atau menyetujui PR sendiri, dan jangan force push ke cabang orang lain.

## Trello dan AI agent

Status kerja dicatat di board Trello **ClassGate** dengan list `Task`, `In Progress`, `Review`, dan `Done`. Anggota yang memakai AI agent dapat menghubungkannya lewat MCP resmi Trello; langkah koneksi ada di [docs/runbooks/trello-agent.md](docs/runbooks/trello-agent.md). Prompt siap tempel ada di [docs/prompts/trello-agent.md](docs/prompts/trello-agent.md).

Gunakan akun Trello masing-masing. Jangan berbagi token pribadi atau kredensial bersama. Agent hanya boleh memindahkan kartu yang ditugaskan kepadanya, dan kartu baru boleh masuk `Done` setelah PR di-merge ke `develop`.

## Yang tidak boleh masuk Git

Repo ini publik. Daftar berikut wajib dihindari di commit, PR, issue, komentar, dan prompt AI agent:

- isi `.env`;
- sandi atau akun RTSP kamera;
- SSID dan sandi Wi-Fi sekolah;
- token WhatsApp/Meta;
- kredensial tunnel Cloudflare (`*.json` hasil `cloudflared tunnel create`, `cert.pem`);
- kunci Ed25519/AES node;
- IP asli perangkat sekolah dan domain/hostname internal;
- data, foto, atau rekaman siswa, guru, dan relawan;
- nomor telepon asli.

Bila rahasia terlanjur ter-commit, **rotasi/ganti rahasianya lebih dulu**, baru bersihkan riwayat. Menghapus commit saja tidak cukup karena repo publik bisa sudah disalin orang.

## Sebelum membuka PR

- `make check` hijau.
- Template PR terisi, termasuk kriteria terima dan invarian yang relevan.
- Tidak ada perubahan di luar path tugas, atau alasannya ditulis di PR.
- Kartu Trello ditautkan ke PR.

Aturan pengambilalihan tugas saat anggota berhalangan ada di SSOT §16.9.
