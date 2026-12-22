# Runbook WhatsApp (ST-13)

Rujukan: SSOT §3 (INV-07, INV-08, INV-09), §9.6.

## Mode

| `NOTIFY_MODE` | Akibat |
|---|---|
| `SHADOW` (bawaan) | Pesan `RELEASE` ditandai `SHADOW`. Tidak ada permintaan ke Meta. |
| `LIVE` | Pesan dikirim lewat Graph API. **Hanya setelah ada persetujuan tertulis sekolah.** |

Pesan yang sudah ditandai `SHADOW` tidak ikut terkirim saat mode diganti ke `LIVE`.

## Menyiapkan Meta

1. Buat aplikasi WhatsApp Business dan nomor pengirim.
2. Ajukan templat `classgate_alfa_v1`: kategori *utility*, bahasa Indonesia (`id`), empat variabel isi:

   > {{1}} belum tercatat hadir dan telah diverifikasi guru pada {{2}}, {{3}}. Lihat detail atau ajukan koreksi di portal: {{4}}. Terima kasih.

   Urutan variabel: nama siswa, tanggal, jam dan mata pelajaran, alamat portal.
3. Isi di `.env` hub: `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_VERIFY_TOKEN` (acak, buat sendiri), `WHATSAPP_APP_SECRET`, `PORTAL_URL`.
4. Daftarkan webhook `https://<domain>/api/v1/webhooks/whatsapp` dengan token verifikasi yang sama, lalu langganan bidang `messages`.
5. Versi Graph API bawaan ada di `Settings.whatsapp_graph_version`. Periksa masa berlakunya di Meta dan ganti lewat `WHATSAPP_GRAPH_VERSION` bila perlu.

## Membaca `status_kirim`

| Nilai | Arti |
|---|---|
| `MENUNGGU` | Menunggu giliran atau ulangan 1, 5, 15 menit |
| `TERKIRIM`, `DITERIMA`, `DIBACA` | Diterima Meta, sampai di ponsel, dibaca |
| `GAGAL` | Ditolak setelah 3 ulangan, nomor tidak valid, atau hasil kirim tidak diketahui. Pesan tetap ada di portal. |

Baris `GAGAL` jangan diubah kembali ke `MENUNGGU` secara manual: hasil yang tidak diketahui mungkin sudah sampai ke wali.

## Status uji

Diuji dengan Graph API palsu. Pengiriman nyata lewat akun Meta belum pernah dilakukan.
