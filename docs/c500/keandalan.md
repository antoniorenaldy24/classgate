# Keandalan dan beban (ST-17)

Rujukan: SSOT §14; C300 TC-25, 29, 34, 35, 38, 40, 41.

**Semua angka berasal dari simulasi di laptop pengembang** (WSL2 Ubuntu 22.04, 16 vCPU, 15 GB RAM), 23-12-2026. Belum ada pengukuran
di PC TU, server sekolah, atau dengan kamera sungguhan. Untuk laporan C500, ulangi di perangkat sekolah.

| Uji | Batas | Hasil simulasi | Status |
|---|---|---|---|
| TC-29: 60 guru + 30 node, 60 s | galat ≤ 1% (NF-03) | 0 dari 1.953 permintaan gagal | lulus di simulasi |
| TC-29: CPU node ≤ 50% | NF-03 | – | belum: perlu node dengan kamera |
| Halaman guru beserta datanya | p95 ≤ 2,0 s (NF-02) | p95 54 ms | lulus di simulasi |
| TC-34: 8 jam offline, 5 sesi | 100% tersimpan, sinkron ≤ 3 menit, 0 duplikat (NF-08) | 514 event utuh, termasuk balasan hub yang hilang di tengah sinkron | lulus, waktu dipercepat |
| TC-40: node kelas kedua | ≤ 30 menit, tanpa ubah kode hub (NF-14) | 30 node terdaftar otomatis | lulus di simulasi |
| TC-41: `kill -9` layanan node | ≤ 15 s (NF-15) | 5,7 s; 3,9 s; 5,7 s | lulus di systemd WSL |
| `kill -9` hub saat beban | – | kembali 2,0 s, rantai audit utuh | – |
| TC-35: pulihkan cadangan | ≤ 2 jam (NF-09) | 19 s, 1.110 event identik | lulus di simulasi |
| TC-38: ubah `event_node`/`log_audit` | ditolak, terdeteksi 100% (NF-12) | ditolak untuk pemilik dan akun aplikasi; 15 dari 15 jenis perubahan terdeteksi; TLS 1.1 ditolak | lulus |
| TC-25: rute tunnel | hanya portal | 11 dari 11 rute lain menjawab 404 | lulus lokal; belum lewat Cloudflare |

## Yang ditemukan uji beban

Uji pertama lolos batas galat (0,48%), tetapi data layar Verifikasi Sesi memakan p95 6,9 s. StatusDeriver memuat deteksi seluruh sekolah
dan menulis ulang semua baris pada setiap pembukaan layar. Setelah diperbaiki: p95 30 ms dan CPU hub turun dari 144% ke 11%.

## Mengulang

- Beban: `tests/load/README.md`
- Offline 8 jam dan node kedua: `uv run --all-packages pytest tests/test_reliability.py`
- Append-only: `hub/classgate_hub/tests/test_postgres.py` (juga berjalan di CI)
