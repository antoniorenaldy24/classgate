# ADR-0002: Kamera Tapo C100 lewat Wi-Fi sekolah

- Status: accepted (keputusan 14-12-2026, dicatat 23-12-2026)
- Tanggal: 2026-12-14
- Pemilik: ST
- Rujukan: SSOT §4.3, §4.5, TASKS ST-09

## Konteks

Mitra tidak mengeluarkan biaya dan tembok tidak boleh dibor. Tim sudah membeli Tapo C100, yang hanya mendukung Wi-Fi 2,4 GHz.

## Keputusan

Memakai Tapo C100 di Wi-Fi sekolah dengan IP reservasi. Node membaca `stream1` lewat RTSP. Kamera wajib lulus uji penerimaan
SSOT §4.3 pada jam pelajaran sebelum PQT.

## Alternatif yang dipertimbangkan

- A: SSID/VLAN khusus perangkat. Dipakai bila ada *client isolation* atau Admin TI memintanya.
- B1: repeater 2,4 GHz. Dipakai bila sinyal di pintu kurang.
- B2: router khusus di ruang TU. Hanya bila jangkauannya sampai ke kelas.
- C: Tapo C202 dengan kabel. Pilihan terakhir karena perlu menarik kabel.

## Dampak

- Risiko yang diterima mitra: perangkat lain di LAN dapat mencoba port 554 kamera. Mitigasi: sandi kuat, atau jalur A/B2.
- Gangguan Wi-Fi membuat sesi *tainted*: siswa tidak dianggap alfa dan notifikasi ditahan.

## Tindak lanjut

Survei dan uji penerimaan mengikuti `docs/runbooks/kamera.md`. Bila gagal, jalur pengganti dicatat sebagai ADR baru.
