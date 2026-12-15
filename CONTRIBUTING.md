# Berkontribusi

Repo ini publik dan dikerjakan tiga lab: SC, ST, dan RPL. Baca [SSOT.md](SSOT.md) minimal §3 (invarian) dan §16 (alur kerja), lalu [AGENTS.md](AGENTS.md) bila memakai AI agent.

## Alur harian

1. Ambil kartu Trello dengan ID tugas bila tersedia, lalu pindahkan ke **In Progress**.
2. Perbarui `develop`. Cabang pendek opsional; boleh langsung bekerja di `develop`.
3. Kerjakan perubahan. Boleh menyentuh path lab lain; tulis alasannya di commit atau chat.
4. Jalankan tes yang relevan atau `make check` bila memungkinkan.
5. Commit dan push ke `develop`. PR boleh dipakai bila membantu, tetapi **tidak wajib**.
6. Minta review bila perlu. Tidak ada validator wajib yang menahan merge; merge `develop` ke `main` saat milestone siap.

## Aturan commit dan merge

- Cantumkan ID tugas di judul commit bila ada, contoh `feat(contracts): ... [J-01]`.
- Jangan force-push `main` atau `develop`. Jangan menimpa pekerjaan orang lain tanpa koordinasi.
- Tidak ada kewajiban PR, approval, label `contract-change`, atau status CI wajib.
- Perilaku baru sebaiknya disertai uji otomatis. Uji memakai data fiktif dari `contracts/fixtures/`.
- `contracts/`, `SSOT.md`, dan `.github/` boleh diubah langsung. Beri tahu perubahan yang berdampak luas; perubahan besar sebaiknya dicatat ADR.

## Trello dan AI agent

Status kerja dicatat di board Trello **ClassGate** dengan list `Task`, `In Progress`, `Review` (opsional), dan `Done`. Anggota yang memakai AI agent dapat menghubungkannya lewat MCP resmi Trello; langkah koneksi ada di [docs/runbooks/trello-agent.md](docs/runbooks/trello-agent.md).

Gunakan akun Trello masing-masing. Jangan berbagi token pribadi atau kredensial bersama. Agent boleh memindahkan kartu yang dikerjakannya dan memindahkan ke `Done` setelah perubahan ada di `develop`.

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

## Sebelum push atau merge

- Tes relevan sudah dijalankan atau alasannya dicatat.
- Tidak ada rahasia/data asli yang ikut.
- Kartu Trello diperbarui bila dipakai.

Aturan pengambilalihan tugas ada di SSOT §16.9.
