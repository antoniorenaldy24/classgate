# Skenario emas J-03

Setiap folder berisi:

- `events.json` — amplop event bertanda tangan yang membentuk alur kejadian;
- `context.json` — keadaan sesi, verifikasi, izin, dan titik uji;
- `expected.json` — status akhir pada titik uji, keputusan PNC, AIG, dan ESS.

Semua event divalidasi terhadap `contracts/event.schema.json`; rantai `seq`,
`prev_hash`, `hash`, dan tanda tangan memakai kunci uji dari
`contracts/fixtures/hash_vectors.json`.

| Folder | Fokus |
|---|---|
| `tc19-k2-inheritance` | K-2: HADIR sesi 1 diwariskan sebagai LANJUTAN di sesi 2. |
| `tc20-k4-reset` | K-4: sesudah titik reset, status tidak diwariskan. |
| `tc21-hitung-kepala` | Verifikasi tertahan saat hitung kepala 31 vs sistem 32. |
| `tc22-terlambat-pasca-verifikasi` | Masuk setelah verifikasi → TERLAMBAT, tanpa pesan alfa. |
| `tc23-tainted-release-aal1` | Sesi tainted, semua ALFA eksplisit → PNC RELEASE AAL1. |
| `session-gap` | HADIR lalu ALFA setelah reset → kasus SESSION_GAP. |
| `spot-mismatch` | Audit acak "tidak ada" pada siswa DETECTED → kasus SPOT_MISMATCH. |
| `izin-menunggu` | Izin MENUNGGU yang mencakup sesi menahan PNC. |
| `ess-4-minggu` | ESS empat minggu dengan N_efektif 20: 0,105 → 0,2085 → 0,35595 → 0,249165. |

`expected.json` mencakup seluruh `scope_siswa` pada setiap sesi di
`context.json`. Beberapa skenario sengaja hanya memeriksa siswa target agar
sinyal yang diuji tidak tercampur dengan 31 siswa lain; `scope_siswa`
menyatakan cakupannya secara eksplisit. Titik uji beberapa skenario berada
ketika sesi masih `BERJALAN` atau sebelum verifikasi disimpan, jadi
`status_akhir` berarti status pada `titik_uji`, bukan selalu status sesudah
FINAL.

PNC di fixture ini adalah keputusan outbox sebelum Dispatcher; mode SHADOW
tidak diubah dan tidak ada pengiriman WhatsApp nyata.
