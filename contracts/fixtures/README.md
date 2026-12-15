# Fixture J-03

Data di folder ini **sintetis** dan hanya untuk pengujian. Nama, NISN, nomor
WhatsApp, dan akun guru tidak diambil dari orang nyata. Nomor WhatsApp memakai
rentang fiktif `+62800000xxxx` dan NISN memakai awalan `0099`.

- `roster.json` — 32 siswa kelas X-1 beserta wali dan nomor WhatsApp.
- `guru.json` — guru mapel, wali kelas, dan guru BK.
- `jadwal.json` — 25 sesi satu minggu, lima sesi per hari, dengan `reset_sebelum`.
- `impor/` — CSV sumber impor (guru, siswa, wali murid, jadwal).
- `events/` — contoh valid/tidak valid J-01 untuk skema event.
- `hash_vectors.json` — vektor tetap hash dan tanda tangan J-01.
- `scenarios/` — rangkaian event emas dan `expected.json` J-03.

Semua timestamp memakai zona `+07:00`. Kunci di `hash_vectors.json` hanya kunci
uji dan tidak boleh dipakai di node atau hub.
