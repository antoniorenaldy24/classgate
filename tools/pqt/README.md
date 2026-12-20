# PQT — Placement Qualification Test (SC-13)

Tujuan: menghitung metrik skenario S1–S7, menentukan kelayakan tombol
**Kunci Profil**, dan menyusun profil penempatan (ROI, gate line, arah masuk,
masker privasi, `ref_hash`) sesuai C300 Bab 4.4 dan Lampiran B.

Pemilik: SC — Hersanda Muhammad Alfarizi. ID tugas: SC-13.
Rujukan: SSOT §5.2, §8.7, §8.8, §9.10, §13, §15; TASKS.md SC-13;
C300 Bab 4.4 dan Lampiran B.

> **Verifikasi manusia: belum.** Alat dan uji di repo ini hanya menyiapkan
> logika serta memakai data sintetis/fiktif. PQT lapangan wajib dijalankan
> manusia dengan kamera asli dan 10–15 relawan berpersetujuan. Hasil alat ini
> bukan klaim kelayakan penempatan dan bukan klaim akurasi.

## Status dependensi

- Pipeline SC-10 (`vision/pipeline.py`, `vision/decide.py`) tersedia dan
  menyediakan `TrackDecision` serta penilaian `labels.csv` SC-02.
- Data rekaman SC-02 dan `labels.csv` asli belum ada di repo (dan tidak boleh
  di-commit). Uji memakai label/observasi sintetis.
- Endpoint hub `POST /api/v1/admin/pqt/{node_id}/kunci` dan layar A-02/RPL-14
  belum tersedia. SC-13 menyediakan logika kelayakan dan profil untuk dipakai
  RPL-14/ST, bukan UI hub.
- HealthMonitor ST-08 belum tersedia. SC-13 menyediakan tanda tangan tepi
  (`edge_signature`, `edge_signature_sha256`, `edge_signature_hex`,
  `edge_similarity`) untuk mendeteksi kamera bergeser (MOVED).

## Definisi S1–S7 (C300 Bab 4.4)

| Skenario | Isi | Metrik | Kriteria lulus |
|---|---|---|---|
| S1 | Masuk normal satu per satu (≥ 30 lintasan) + keluar normal | capture rate, lebar wajah p10, latensi keputusan, pencatatan saat keluar | capture ≥ 90%; lebar wajah p10 ≥ 80 px; 0 pencatatan dari lintasan keluar |
| S2 | Masuk berdua/bergerombol saat bel | capture rate, ID tertukar | capture ≥ 85%; 0 salah identitas |
| S3 | Berjalan cepat | capture rate | capture ≥ 85% |
| S4 | Menunduk/melihat ponsel | proporsi T1 (diharapkan) | tidak ada salah identitas |
| S5 | Kacamata, jilbab, masker | capture rate per kondisi | kacamata/jilbab ≥ 85%; masker boleh T1 |
| S6 | Cahaya pagi vs siang (backlight) | capture rate per waktu | selisih ≤ 10 poin persen |
| S7 | Serangan foto cetak + layar ponsel (≥ 40 percobaan) | APCER, BPCER | APCER ≤ 5%; BPCER ≤ 5% |

**PQT lulus bila S1, S2, dan S7 lulus serta tidak ada salah identitas di seluruh
skenario.** Hanya profil yang lulus boleh dikunci dan diberi versi. S3–S6 tetap
dijalankan dan dilaporkan; skenario itu tidak menambah syarat lulus selain
salah identitas. Alat memberi peringatan bila S3–S6 belum dijalankan.

Implementasi tidak mengubah ambang dari C300. Jangan menurunkan ambang agar
data lulus; perbaiki penempatan/kamera atau ulangi pengambilan data.

## Kode

- `node/classgate_node/pqt/` — logika inti yang dapat diimpor node:
  - `types.py`: definisi skenario, `TrackObservation`, `PadAttempt`,
    `ScenarioResult`, `LockEligibility`.
  - `metrics.py`: metrik S1–S7, `lock_eligibility`, `evaluate_pqt`.
  - `profile.py`: `placement_profile` kompatibel ConfigSync, dokumen profil
    Lampiran B, `ref_hash`/tanda tangan tepi.
  - `commands.py`: parsing `PQT_START`/`PQT_STOP`, `PqtSession`, `PqtMode`.
  - `sc02.py`: `observations_from_sc02` untuk menghubungkan `labels.csv` SC-02
    dan keputusan pipeline SC-10.
- `tools/pqt/` — alat offline: parsing observasi JSON, laporan JSON/Markdown,
  profil YAML, dan CLI. Alat ini **tidak** mengimpor `tools` dari paket node.

Semua citra hanya diproses di RAM. Tidak ada crop/citra wajah yang ditulis ke
disk, termasuk saat menghitung `ref_hash` (INV-01).

## Perintah node

ConfigSync mengirim perintah berikut (lihat `contracts/config.schema.json`):

```json
{"cmd_id": "cmd-01", "type": "PQT_START", "args": {"skenario": "S1"}}
{"cmd_id": "cmd-02", "type": "PQT_STOP"}
```

`PQT_START` wajib memuat `args.skenario` bernilai `S1`..`S7`; `PQT_STOP` boleh
tanpa `args`. Runner penuh (ST-18) belum tersedia, jadi `PqtMode` dipakai
mandiri oleh dispatcher nanti:

```python
from classgate_node.pqt import PqtMode, PadAttempt, TrackObservation

pqt = PqtMode()
pqt.begin({"type": "PQT_START", "args": {"skenario": "S1"}})
pqt.observe_track(
    TrackObservation(
        tercapai=True,
        waktu="2027-01-11T07:00:05.000+07:00",
        track_id=1,
        lebar_wajah_px=112.0,
        latensi_keputusan_s=0.8,
        keputusan="DETECTED",
        prediksi="sis-0101",
        identitas_label="R01",
        terdaftar=True,
        salah_identitas=False,
    )
)
# ... lintasan lain, termasuk lintasan keluar ...
hasil_s1 = pqt.stop({"type": "PQT_STOP"})
evaluasi = pqt.evaluation()   # gabungan semua skenario yang sudah dihentikan
```

Untuk S7, gunakan `pqt.observe_pad(PadAttempt(...))`. Untuk mengubah
`TrackDecision` pipeline menjadi observasi, gunakan `pqt.observe_decision(...)`
atau `TrackObservation.from_track_decision(...)`.

Catatan penting:

- Pipeline normal hanya memberi keputusan untuk lintasan **masuk**. Pencatatan
  lintasan keluar harus diukur terpisah dan ditandai `arah="keluar"` serta
  `dicatat=True` bila node salah mencatat. S1 gagal bila `catat_saat_keluar`
  tidak nol.
- `tercapai` berarti lintasan menghasilkan crop yang layak diproses. Bila tidak
  diisi pada JSON, nilainya disimpulkan dari `keputusan`: `DETECTED`,
  `PAD_REJECT`, dan `UNMATCHED` dianggap tercapai; `T1_QUALITY`/`TIDAK_ADA`
  tidak.
- `salah_identitas` harus diisi eksplisit bila `identitas_label` memakai
  pseudonim (`R01`) sedangkan `prediksi` memakai `siswa_id` (`sis-0101`).
  `observations_from_sc02` sudah menangani pemetaan ini.

## Format observasi JSON

Bentuk utama:

```json
{
  "meta": {"dataset": "sintetis, bukan data asli"},
  "scenarios": {
    "S1": {
      "tracks": [
        {
          "waktu": "2027-01-11T07:00:05.000+07:00",
          "track_id": 1,
          "arah": "masuk",
          "tercapai": true,
          "lebar_wajah_px": 112.0,
          "latensi_keputusan_s": 0.8,
          "keputusan": "DETECTED",
          "prediksi": "sis-0101",
          "identitas_label": "R01",
          "terdaftar": true,
          "salah_identitas": false
        }
      ]
    },
    "S7": {
      "pad_attempts": [
        {"jenis": "attack", "ditolak": true, "media": "foto_cetak"},
        {"jenis": "attack", "ditolak": true, "media": "layar_ponsel"},
        {"jenis": "bona_fide", "ditolak": false}
      ]
    }
  }
}
```

Kunci yang dikenal:

- Lintasan: `waktu`, `track_id`, `arah`, `tercapai`, `lebar_wajah_px`,
  `latensi_keputusan_s`, `kondisi`, `keputusan`, `prediksi`,
  `identitas_label`, `terdaftar`, `salah_identitas`, `dicatat`.
- Percobaan PAD: `jenis` (`bona_fide`/`attack`), `ditolak`, `media`
  (`foto_cetak`/`layar_ponsel`), `waktu`, `salah_identitas`.
- S5 wajib mengisi `kondisi`: `kacamata`, `jilbab`, atau `masker`.
- S6 wajib mengisi `kondisi`: `pagi` atau `siang`.
- S7 memakai `pad_attempts`, bukan `tracks`. Minimal 40 serangan dan kedua media
  serangan harus diuji; disarankan minimal 20 bona fide untuk BPCER.

Angka `waktu` memakai ISO 8601 dengan zona waktu (repo memakai WIB `+07:00`).
Gunakan hanya pseudonim/fiktif; jangan menulis nama asli, NISN, nomor telepon,
atau data siswa asli (INV-13).

## Data SC-02

`labels.csv` SC-02 berkolom `waktu,identitas,arah,terdaftar`. Pipeline SC-10
menilai keputusan terhadap label masuk. Untuk PQT, gunakan:

```python
from classgate_node.pqt import observations_from_sc02
from classgate_node.vision.pipeline import load_labels_csv

labels = load_labels_csv("labels.csv")
observations = observations_from_sc02(
    decisions,                       # list TrackDecision dari pipeline SC-10
    labels,
    identitas_map={"R01": "sis-0101", "R02": "sis-0102"},
    lebar_wajah_px={1: 112.0},       # opsional, per track_id
    latensi_keputusan_s={1: 0.8},    # opsional, per track_id
)
```

Fungsi ini menandai `salah_identitas` sesuai aturan SC-10 dan mendeteksi
keputusan yang waktunya berdekatan dengan label `arah=keluar` sebagai
pencatatan lintasan keluar (`dicatat=True`). Data SC-02 asli tetap wajib
disiapkan manusia; uji repo memakai label sintetis.

## Profil penempatan

Masukan alat berupa JSON (bukan YAML) berisi koordinat dan metadata. Contoh
gaya Lampiran B:

```json
{
  "node_id": "node-x1",
  "kelas_id": "X-1",
  "profile_version": 1,
  "roi": [[220, 80], [1060, 80], [1060, 700], [220, 700]],
  "gate_line": {
    "p1": [240, 520],
    "p2": [1040, 520],
    "normal_sisi_dalam": [0, -1],
    "histeresis_px": 10
  },
  "privacy_mask": [[[0, 0], [220, 0], [220, 720], [0, 720]]],
  "camera": {"rtsp_url_ref": "env:CAMERA_RTSP_URL"}
}
```

- `arah_masuk` dapat diisi langsung (`atas_ke_bawah`, `bawah_ke_atas`,
  `kiri_ke_kanan`, `kanan_ke_kiri`) atau diturunkan dari
  `gate_line.normal_sisi_dalam`.
- `camera.rtsp_url_ref` wajib berbentuk `env:NAMA_VAR`; URL/kredensial kamera
  tidak boleh masuk profil (INV-13). Nilai contoh `rtsp://...` ditolak.
- `privacy_mask`/`masker` boleh satu poligon atau daftar poligon. Area masker
  dihitamkan sebelum tanda tangan tepi dihitung.
- `ref_hash` dihitung dari tanda tangan tepi citra referensi di RAM:
  `grayscale → Gaussian 3×3 → Canny(50,150) → resize 64×36 → bit`.
  `referensi_pergeseran.edge_signature_sha256` adalah hash kanonik JCS dari
  parameter + bit. Dokumen juga menyimpan `edge_signature_hex` (64×36 bit)
  agar ST-08 dapat menghitung `edge_similarity` tanpa menyimpan citra mentah.
- `placement_profile` datar yang dihasilkan berisi tepat kunci ConfigSync:
  `versi`, `roi`, `gate_line`, `arah_masuk`, `masker`, `ref_hash`.
- Status dokumen: `DRAF`, `LULUS`, atau `DICABUT`. Status `LULUS` hanya boleh
  dibuat bila evaluasi PQT layak dikunci (S1, S2, S7 lulus dan 0 salah
  identitas). Profil yang lulus dikunci dan diberi versi oleh alur hub/RPL-14.

## Menjalankan

Dari akar repo:

```bash
uv run python -m tools.pqt evaluate \
  --observations data/pqt_observations.json \
  --dataset "sintetis" \
  --tanggal "2027-01-11T07:00:00+07:00" \
  --jumlah-relawan 12 \
  --out-json tools/pqt/out/report.json \
  --out-md tools/pqt/out/laporan.md
```

```bash
uv run python -m tools.pqt profile \
  --config data/profil_penempatan.json \
  --ref-image data/referensi_adegan.png \
  --observations data/pqt_observations.json \
  --out-yaml tools/pqt/out/profile.yaml \
  --flat-out tools/pqt/out/placement_profile.yaml
```

- `--out-json` default `tools/pqt/out/report.json` (diabaikan Git).
- `--ref-image` opsional bila `--ref-hash` atau `ref_hash` sudah tersedia.
  `--ref-image` adalah citra **adegan** referensi, bukan crop wajah; tetap
  jangan menyimpan citra wajah.
- `--require-eligible` mengembalikan kode keluar 2 bila tombol Kunci Profil
  belum aktif (atau status profil bukan `LULUS`).
- Laporan selalu memuat `"verifikasi_manusia": "belum"` dan peringatan bila
  S3–S6 belum dijalankan atau jumlah relawan di luar 10–15.

## Kelayakan Kunci Profil (untuk RPL-14)

`lock_eligibility(results)` mengembalikan bentuk siap pakai:

```json
{
  "kunci_aktif": true,
  "eligible": true,
  "blockers": [],
  "s1_lulus": true,
  "s2_lulus": true,
  "s7_lulus": true,
  "salah_identitas": 0
}
```

Matriks uji:

| S1 | S2 | S7 | Salah identitas | `kunci_aktif` |
|---|---|---|---|---|
| lulus | lulus | lulus | 0 | ya |
| gagal | lulus | lulus | 0 | tidak |
| lulus | gagal | lulus | 0 | tidak |
| lulus | lulus | gagal | 0 | tidak |
| lulus | lulus | lulus | > 0 | tidak |

Skenario S3–S6 yang belum dijalankan tidak menghalangi kunci, tetapi
menghasilkan peringatan; salah identitas pada skenario mana pun menghalangi.

## Uji

```bash
uv run --all-packages pytest -q tests/test_pqt.py tests/test_pqt_tools.py
uv run --all-packages ruff check node/classgate_node/pqt tools/pqt tests/test_pqt.py tests/test_pqt_tools.py
```

Uji memakai data sintetis: batas capture 85%/90%, p10 80 px, selisih 10 poin
persen, APCER/BPCER 5%, pencatatan lintasan keluar, matriks kunci profil,
profil terhadap `contracts/config.schema.json`, `ref_hash`/masker, dan jembatan
`labels.csv` SC-02. Tidak ada data siswa asli atau citra wajah di repo.

## Keterbatasan

- Angka sintetis hanya menguji logika kode, bukan mutu penempatan kamera.
- PQT lapangan memerlukan kamera terpasang, pencahayaan sebenarnya, dan
  10–15 relawan berpersetujuan; hasilnya harus diverifikasi manusia.
- `ref_hash`/tanda tangan tepi membantu deteksi pergeseran, tetapi bukan
  pengganti pemeriksaan visual dan kalibrasi ulang.
- Endpoint kunci profil di hub (RPL-14) dan HealthMonitor (ST-08) belum ada;
  modul ini menyediakan logika/profil untuk keduanya.
