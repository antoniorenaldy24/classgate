# Cadangan dan pemulihan hub

Pemilik: ST. ID tugas: ST-15. Rujukan: SSOT §10.3, NF-09, TC-35.

Isi cadangan: basis data hub dan lampiran izin. Template wajah tidak ada di hub, jadi tidak ikut tercadang; bila VM node hilang,
siswa perlu enrolmen ulang. Cadangan memuat data siswa: simpan di disk terenkripsi (BitLocker/LUKS) yang berbeda dari disk hub.

## Aktifkan

Isi `BACKUP_DIR` di `infra/.env`, lalu:

```bash
sudo cp infra/systemd/classgate-backup.{service,timer} /etc/systemd/system/
sudo systemctl enable --now classgate-backup.timer
sudo systemctl start classgate-backup.service && journalctl -u classgate-backup -n 5
```

Jadwal harian pukul 16.00 WIB, disimpan 14 harian dan 8 mingguan (Minggu). Rantai event dan log audit diperiksa setiap kali;
`systemctl status classgate-backup` menjadi *failed* bila ada yang rusak.

Salin juga `infra/.env` dan `infra/secrets/` sekali ke penyimpanan luring. Tanpa sertifikat yang sama, sidik jari di semua node
harus diganti setelah pemulihan.

## Pulihkan

Di mesin baru, pasang repo pada versi di `versi.txt` dalam folder cadangan, kembalikan `infra/.env` dan `infra/secrets/`, lalu:

```bash
infra/backup/restore.sh /var/backups/classgate/daily/2027-01-11
```

Skrip menolak basis data yang sudah berisi. Untuk memulihkan di mesin yang sama, pastikan cadangan utuh
(`sha256sum -c SHA256SUMS`), lalu hapus data lama dengan sengaja: `docker compose down -v`. **Perintah itu menghapus seluruh data hub.**

Setelah pulih, `seq` hub lebih kecil daripada node. Node mengirim ulang event sesudah cadangan yang masih disimpannya
(30 hari); koreksi guru dan izin setelah cadangan harus dimasukkan lagi.

## Latihan

| Tanggal | Lingkungan | Data | Hasil |
|---|---|---|---|
| 23-12-2026 | WSL2 Ubuntu 22.04, kontainer dan volume baru | 1.110 event, 4.320 baris kehadiran simulasi | Pulih 19 s; hash rantai event identik; lampiran ada; append-only aktif |
| | Server sekolah | | belum dilakukan |
