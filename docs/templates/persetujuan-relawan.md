# Persetujuan Relawan Rekaman Wajah dan Uji PAD (SC-02)

> **Templat.** Cetak dan tanda tangani sebelum perekaman dimulai. Formulir yang
> sudah diisi adalah data pribadi: simpan salinan bertanda tangan di luar Git
> bersama pemetaan pseudonim, jangan pernah menaruhnya di repo, Trello, chat,
> atau prompt AI. Formulir ini hanya untuk relawan dewasa (mahasiswa/anggota
> tim, usia ≥ 18 tahun), bukan untuk siswa sekolah.

Saya yang bertanda tangan di bawah ini:

- Nama lengkap: ______________________________________________________________
- NIM/instansi: ______________________________________________________________
- Kontak (opsional): _________________________________________________________
- Tanggal lahir/usia: ________________________________________________________

menyatakan bahwa saya telah membaca, memahami, dan mendapatkan penjelasan lisan
tentang pengujian internal **ClassGate** (sistem pencatatan kehadiran berbasis
kamera) untuk pengembangan dan evaluasi akurasi di laboratorium kampus. Saya
memberikan persetujuan **secara sukarela** untuk hal-hal berikut:

## Lingkup persetujuan

Centang bagian yang disetujui:

- [ ] **A. Rekaman pintu tiruan L2 (wajib untuk dataset SC-02).** Saya bersedia
  direkam oleh kamera Tapo C100 yang diarahkan ke pintu tiruan, termasuk
  berjalan masuk dan keluar melewati garis pintu dengan variasi kecepatan,
  posisi tubuh, kacamata/masker, atau membawa tas.
- [ ] **B. Uji serangan presentasi (khusus anggota tim).** Saya bersedia wajah
  saya digunakan pada uji serangan foto cetak dan layar HP untuk menguji deteksi
  serangan PAD. Saya dapat memilih tidak ikut bagian B tanpa memengaruhi bagian
  A.
- [ ] **C. Wajah tampil di laporan (opsional).** Saya mengizinkan gambar uji yang
  memperlihatkan wajah saya dimuat di laporan dan presentasi capstone. Bila tidak
  dicentang, wajah saya diburamkan. Laporan yang sudah dikumpulkan atau dibagikan
  tidak selalu bisa ditarik kembali.

## Data yang dikumpulkan dan cara penggunaannya

- **Data:** rekaman video wajah dan gerak tubuh di pintu tiruan, serta foto uji
  serangan (bila bagian B disetujui). Audio tidak direkam (kamera/ffmpeg
  menonaktifkan audio).
- **Tujuan:** membangun dan menguji dataset internal ClassGate (SC-02) untuk
  mengukur deteksi wajah, pengenalan wajah, dan PAD. Data tidak dipakai untuk
  penilaian akademik, kehadiran, atau pengawasan di sekolah.
- **Akses:** hanya anggota tim ClassGate yang terlibat SC-02.
- **Pseudonim:** di repo dan laporan, saya hanya dikenal dengan kode
  `R01`–`R15` (atau pseudonim lain yang setara). Pemetaan pseudonim ke nama asli
  disimpan di luar Git bersama formulir ini.
- **Penyimpanan:** rekaman dan foto uji disimpan dalam bentuk terenkripsi
  (AES-256-GCM) di folder bersama tim **di luar repo Git**. Kunci enkripsi
  disimpan terpisah dan hanya dapat diakses tim. Data tidak diunggah ke GitHub,
  Trello, layanan cloud, atau dibagikan ke publik, kecuali gambar laporan yang
  saya izinkan di bagian C. Rekaman dinilai oleh program di komputer tim dan tidak
  dikirim ke layanan AI. Kamera tidak memakai
  microSD, penyimpanan awan Tapo Care, deteksi gerak, atau notifikasi.
- **Retensi:** data disimpan sampai pengujian C500 selesai, lalu dihapus. Saya
  dapat menarik persetujuan kapan saja dengan menghubungi tim ClassGate; data
  saya akan dihapus dalam waktu paling lambat **7 hari** setelah permintaan
  diterima. Penarikan persetujuan tidak menimbulkan sanksi atau dampak pada
  studi saya.
- **Risiko dan perlindungan:** wajah adalah data biometrik sensitif. Tim
  membatasi akses, tidak menampilkan rekaman di ruang publik, dan menghapus
  salinan sementara (plaintext) setelah analisis. Saya dapat meminta informasi
  atau meminta penghapusan melalui kontak tim di bawah.

## Pernyataan

Saya menyatakan setuju untuk berpartisipasi dalam pengujian ini, telah diberi
kesempatan bertanya, dan memahami bahwa saya dapat berhenti kapan saja tanpa
perlu menjelaskan alasan.

| Peserta | Penanggung jawab / saksi |
|---|---|
| Tanda tangan: ________________ | Tanda tangan: ________________ |
| Nama jelas: __________________ | Nama jelas: __________________ |
| Tanggal (WIB): ______________ | Tanggal (WIB): ______________ |

Kontak tim ClassGate untuk pertanyaan/penarikan persetujuan:
`[isi kanal kontak tim yang dipantau; jangan tulis nomor pribadi siswa]`

**Catatan penyimpanan untuk tim (hapus saat mencetak):**

1. Isi formulir sekali per relawan **sebelum** sesi rekaman pertama.
2. Simpan formulir bertanda tangan (scan/PDF) di folder tim di luar Git,
   misalnya `~/classgate-data/sc02/persetujuan/`, dengan izin berkas terbatas.
3. Catat pemetaan `R01` → nama asli di berkas terpisah di luar Git; jangan
   pernah menyalin nama asli, NIM, atau kontak ke `labels.csv`, repo, Trello,
  chat, atau log.
4. Bila relawan menarik diri, hapus rekaman yang memuat orang tersebut dan
   perbarui `labels.csv` dalam 7 hari; simpan bukti tindakan di luar Git.
