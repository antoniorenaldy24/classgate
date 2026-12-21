# Laporan akurasi lapangan C500 (SC-16)

Tujuan: menyiapkan kode dan panduan bab akurasi lapangan C500 dari ekspor
agregat hub: **capture rate harian**, **proporsi T1**, **FRR estimasi dari
koreksi guru**, dan **insiden PAD**.

Pemilik: SC — Hersanda Muhammad Alfarizi. ID tugas: SC-16.
Rujukan: SSOT §9.9, §10.1, §14.2 (TC-03, TC-33), §15.1, §17; TASKS.md SC-16.

> **Belum ada data lapangan. Verifikasi manusia: belum.** Pengujian lapangan
> C500 (TC-03, TC-33) wajib dilakukan manusia di sekolah dengan data yang
> diizinkan. Alat ini hanya menyiapkan perhitungan, validasi, dan kerangka
> bab laporan. Angka dari `contoh_ekspor.json` adalah **data sintetis** untuk
> menguji kode, bukan hasil pengukuran.

## Batasan privasi

- Jangan pernah memasukkan citra/crop wajah, rekaman, nama asli, NISN, nomor
  telepon, token, atau isi `.env` ke ekspor, repo, log, atau laporan (INV-01,
  INV-13, SSOT §17).
- Ekspor hanya memuat `siswa_id` semu/fiktif dan agregat event. Simpan ekspor
  mentah di luar Git; yang di-commit hanya laporan agregat yang sudah
  diperiksa manusia.
- Alat ini tidak membaca citra dan tidak menulis berkas biometrik.

## Format ekspor JSON

Lihat contoh sintetis di `tools/field_accuracy/contoh_ekspor.json`.

```json
{
  "meta": {
    "dataset": "sintetis contoh, bukan data lapangan",
    "model_version": "sface-w600k-v1",
    "operator": "contoh",
    "sumber": "data fiktif untuk uji alat"
  },
  "events": [
    {
      "type": "DETECTED",
      "ts": "2027-01-11T07:05:00.000+07:00",
      "clock_suspect": false,
      "payload": {"siswa_id": "sis-9001"}
    }
  ],
  "sesi": [
    {"sesi_id": "ses-contoh-1", "tanggal": "2027-01-11", "cakupan": "OK"}
  ],
  "kehadiran": [
    {
      "sesi_id": "ses-contoh-1",
      "siswa_id": "sis-9001",
      "status_hadir": "HADIR",
      "sumber_status": "KAMERA"
    }
  ],
  "koreksi": [
    {
      "sesi_id": "ses-contoh-1",
      "siswa_id": "sis-9002",
      "dari": "BELUM_DIKETAHUI",
      "ke": "TERLAMBAT"
    }
  ]
}
```

Keterangan:

- `meta` opsional. Kunci yang dibaca: `dataset`, `model_version`, `operator`,
  `sumber`. Nilai dari opsi CLI menimpa metadata.
- `events` berisi event node. Jenis yang dihitung: `DETECTED`, `T1_QUALITY`,
  `PAD_REJECT`, dan `UNMATCHED_COUNT`; jenis lain diabaikan.
  - `type` dan `ts` wajib. `clock_suspect` opsional (default `false`). Bila
    `clock_suspect: true`, `diterima_pada` wajib diisi dan tanggal dihitung
    dari waktu terima hub (SSOT §9.9); selain itu tanggal dihitung dari
    `payload.waktu_lintas` bila ada, atau `ts` bila tidak ada. Tanggal selalu
    dalam WIB.
  - `UNMATCHED_COUNT` wajib memiliki `payload.jumlah` bilangan bulat ≥ 0.
  - `PAD_REJECT` boleh memiliki `payload.kandidat_siswa_id`. Tanpa kandidat,
    event tetap dihitung sebagai insiden tetapi tidak membentuk estimasi
    `PAD_ALERT`.
  - Medan amplop lain (mis. `event_id`, `node_id`, `seq`, `prev_hash`, `hash`,
    `sig`) boleh ada dan diabaikan.
- `sesi`: `sesi_id` unik, `tanggal` `YYYY-MM-DD`, `cakupan` salah satu `OK`,
  `DEGRADED`, atau `DOWN`.
- `kehadiran`: pasangan `(sesi_id, siswa_id)` unik dan wajib merujuk sesi yang
  ada. `status_hadir` mengikuti enum SSOT §8.1.
- `koreksi`: wajib merujuk baris `kehadiran` yang ada; `dari` boleh kosong,
  `ke` wajib berisi status hadir yang valid.

Semua kunci lain di luar daftar di atas diabaikan agar ekspor dapat memuat
metadata tambahan tanpa mengubah hasil.

## Definisi metrik

- **Total lintasan** = `DETECTED` + `PAD_REJECT` + Σ `UNMATCHED_COUNT.jumlah` +
  `T1_QUALITY`.
- **Lintasan tercapai** = `DETECTED` + `PAD_REJECT` + Σ
  `UNMATCHED_COUNT.jumlah`. `T1_QUALITY` dihitung sebagai lintasan tidak
  tercapai karena crop tidak layak.
- **Capture rate harian** = lintasan tercapai / total lintasan. Rasio total
  dihitung dari jumlah seluruh hari, bukan rata-rata rasio harian.
- **Proporsi T1** = `T1_QUALITY` / total lintasan.
- **Insiden PAD** = jumlah `PAD_REJECT` per hari; `pad_reject_rate` = jumlah
  `PAD_REJECT` / total lintasan.
- **`PAD_ALERT` estimasi** = jumlah `kandidat_siswa_id` berbeda dengan ≥ 2
  `PAD_REJECT` pada tanggal WIB yang sama, mengikuti aturan `_pad_alert` AIG.
- **Kasus koreksi ke hadir** = siswa-sesi final `HADIR`/`TERLAMBAT` pada sesi
  `OK` yang memiliki setidaknya satu koreksi guru dari status non-hadir ke
  `HADIR`/`TERLAMBAT`.
- **FRR estimasi** = kasus koreksi ke hadir / seluruh siswa-sesi final
  `HADIR`/`TERLAMBAT` pada sesi `OK`. Sesi `DEGRADED`/`DOWN` (tainted)
  dikecualikan dan diberi peringatan.

Angka capture rate, proporsi T1, dan FRR di atas adalah **estimasi
operasional** dari event dan koreksi guru, bukan FMR/FRR laboratorium.

## Menjalankan

Dari akar repo:

```bash
export PATH="$HOME/.local/bin:$PATH"

uv run python -m tools.field_accuracy \
  --export data/ekspor-lapangan-anonim.json \
  --dataset "C500 sekolah 2027-01" \
  --operator "SC" \
  --out-json tools/field_accuracy/out/report.json \
  --out-md docs/c500/akurasi-lapangan.md
```

Opsi:

- `--export` wajib: berkas JSON ekspor.
- `--out-json` default `tools/field_accuracy/out/report.json` (diabaikan Git).
- `--out-md` opsional: tujuan bab Markdown.
- `--dataset`, `--model-version`, `--operator` opsional: menimpa metadata.
- `--require-data` mengembalikan kode keluar 2 bila ekspor belum memuat event
  maupun kehadiran.

Untuk uji alat dengan data sintetis:

```bash
uv run python -m tools.field_accuracy \
  --export tools/field_accuracy/contoh_ekspor.json \
  --out-json /tmp/contoh-lapangan.json \
  --out-md /tmp/contoh-lapangan.md
```

## Keluaran

- JSON (`report_to_dict`) berisi `generated_at`, metadata, `data_tersedia`,
  `ringkasan`, `harian`, dan `peringatan`.
- Markdown (`render_markdown`) berisi definisi metrik, tabel harian dan total,
  peringatan data, batasan C500, serta bagian **Verifikasi manusia** yang
  sengaja dibiarkan `belum` sampai diisi manusia.
- `docs/c500/akurasi-lapangan.md` adalah kerangka yang dihasilkan dari ekspor
  kosong; jangan menggantinya dengan angka lapangan sebelum data dan
  persetujuan tersedia.

## Kelemahan yang wajib dicatat

- `UNMATCHED_COUNT` sudah berupa agregat per jendela 5 menit; alat menjumlahkan
  `payload.jumlah`, bukan jumlah event.
- Koreksi guru ke hadir dapat berasal dari sebab non-kamera (mis. koreksi izin
  atau salah input). Sebaliknya, siswa yang terlewat kamera tetapi tidak
  dikoreksi tidak terhitung. Karena itu FRR ini hanya estimasi.
- Capture rate dari event tidak mengukur lintasan keluar, tamu, atau akurasi
  biometrik; TC-03/TC-04 tetap memerlukan pengujian lapangan.
- Insiden PAD bukan pengganti APCER/BPCER PQT; `PAD_ALERT` estimasi bukan
  status kasus AIG final.
- Event `clock_suspect` tetap dihitung, tetapi tanggalnya mengikuti waktu terima
  hub. Untuk event lain, `payload.waktu_lintas` didahulukan daripada `ts` agar
  konsisten dengan `StatusDeriver`; bila jam node/`waktu_lintas` bergeser,
  nilai harian dapat terpengaruh.

## Langkah manusia untuk TC-03 dan TC-33

1. Pastikan izin sekolah, persetujuan/opt-in, dan aturan retensi SSOT §17
   terpenuhi; jangan menyalin data siswa asli ke repo atau Trello.
2. Ekspor event/sesi/kehadiran/koreksi dari hub dengan `siswa_id` semu, simpan
   ekspor mentah di luar Git.
3. Jalankan alat dengan `--require-data`, periksa peringatan, sesi tainted, dan
   jumlah data. Simpan log perintah sebagai bukti di luar repo.
4. Lakukan pengujian lapangan TC-03 (capture rate, lintasan keluar, tamu,
   akurasi biometrik) dan TC-33 (kalibrasi/akurasi) di sekolah.
5. Isi bagian **Verifikasi manusia** pada bab C500 dengan nama, tanggal,
   metode, dan temuan; jangan menulis klaim lulus sebelum itu.

Uji otomatis alat ini ada di `tests/test_field_accuracy.py`.
