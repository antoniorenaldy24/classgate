# Hari instalasi di sekolah

Pemilik: ST. ID tugas: ST-01, ST-02, ST-07, ST-09, RPL-14, RPL-16. Rujukan: SSOT §4, §12.

Semua yang butuh internet atau waktu lama dikerjakan di rumah. Di sekolah tinggal menyalakan dua VM, menjawab beberapa
pertanyaan, dan memasang kamera.

> Alur hub, node, dan kamera sudah diuji dengan simulasi. Bagian PC TU, VMware, dan Tapo C100 belum pernah dicoba di sekolah.

## Di rumah

1. Buat dua VM menurut [infra/vm/README.md](../../infra/vm/README.md), lalu jalankan di masing-masing VM:

   ```bash
   curl -fsSLO https://raw.githubusercontent.com/antoniorenaldy24/classgate/develop/infra/vm/provision.sh
   sudo bash provision.sh hub     # di vm-hub
   sudo bash provision.sh node    # di vm-node-x1
   ```

   Selesai bila muncul "VM ... siap dibawa". Matikan VM, lalu salin kedua foldernya ke SSD eksternal.
2. Catat alamat MAC kedua VM dan kamera. Kirim ke Admin TI untuk reservasi IP (IT-02, IT-12).
3. Atur kamera di aplikasi Tapo: *Camera Account*, firmware, dan pengerasan di [kamera.md](kamera.md) bagian 2.
4. Minta data dari TU, lalu isi tujuh CSV. Contohnya ada di layar Impor, tombol **Unduh contoh berkas**.
   Simpan berkas asli di luar repo.
5. Minta sekolah menyetujui teks formulir persetujuan (IT-14).

Barang: SSD eksternal, kamera dan adaptor, dudukan, tali pengaman, kertas untuk formulir.

## Di sekolah

**1. Nyalakan VM.** Salin kedua folder VM ke SSD SATA PC TU dan buka di VMware. Bila ditanya, pilih *I moved it* supaya
alamat MAC tetap. Atur VMnet0 *Bridged* ke NIC `Ethernet`.

**2. Hub.** Di `vm-hub`, buat sandi Admin TI saat diminta:

```bash
sudo classgate-pasang
```

**3. Data.** Buka alamat yang ditampilkan, masuk sebagai `admin-ti`, lalu:

- **Impor**: unggah ketujuh CSV sekaligus, kemudian cetak sandi awal guru. Sandi hanya tampil sekali.
- **Persetujuan**: cetak formulir per kelas dan titipkan ke wali kelas.
- **Perangkat**: tekan **Buat kode pasang** untuk kelas X-1. Kode berlaku 24 jam dan hanya sekali.

**4. Kamera.** Pasang di pintu dan sambungkan ke Wi-Fi sekolah lewat aplikasi Tapo.

**5. Node.** Di `vm-node-x1`, jawab alamat hub, kode pasang, IP kamera, dan akun kamera:

```bash
sudo classgate-pasang
```

**6. Perangkat guru.** Pasang `infra/secrets/ca/hub-ca.crt` dari hub sebagai CA tepercaya. Simpan juga alamat verifikasi
cadangan yang tampil di layar Perangkat; alamat itu dipakai saat hub mati.
Pindahkan `infra/secrets/ca/hub-ca.key` ke penyimpanan luring milik Admin TI.

**7. Uji nyala ulang.** Atur VM menyala otomatis ([infra/vm/README.md](../../infra/vm/README.md) bagian 3), nyalakan ulang
PC TU tanpa login, tunggu 5 menit, lalu di kedua VM:

```bash
sudo classgate-periksa
```

Selesai bila tidak ada baris `GAGAL`. Baris `MENUNGGU` adalah langkah berikutnya, bukan kerusakan.

## Sesudah formulir kembali

1. Layar **Persetujuan**: centang siswa yang setuju.
2. Rekam wajah dan uji penempatan kamera (PQT). Keduanya menunggu model wajah dari SC-17.

Sampai saat itu guru mencatat kehadiran secara manual di layar verifikasi.

## Bila ada masalah

| Gejala | Tindakan |
|---|---|
| `classgate-periksa` menampilkan `GAGAL` | Ikuti baris `->` di bawahnya |
| IP hub berubah | Kembalikan `hub-ca.key` dari penyimpanan luring, `sudo classgate-pasang` di hub, lalu kode pasang baru untuk setiap node |
| Sandi atau IP kamera berubah | `sudo classgate-pasang` di node; tekan Enter untuk kode pasang |
| VM node rusak | VM baru, lalu layar Perangkat → **Ganti atau sambung ulang node** |
| Guru lupa sandi | Layar Akun → **Buat sandi awal baru** |
