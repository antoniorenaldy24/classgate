# Firmware ESP32 indikator

Menerima `POST /led` dan melaporkan `GET /health` sesuai [contracts/led.md](../../contracts/led.md).

Pemilik: ST. ID tugas: ST-10. Rujukan: SSOT §8.9.

## Rangkaian

| Warna | GPIO | Arti |
|---|---|---|
| Hijau | 25 | cocok |
| Kuning | 26 | kualitas kurang |
| Merah | 27 | pemeriksaan keaslian wajah gagal |

Setiap LED memakai resistor 220–330 Ω ke GND.

## Memasang

1. Salin `include/secrets.example.h` menjadi `include/secrets.h`, lalu isi nama Wi-Fi, sandi, dan token acak. Berkas itu diabaikan Git.
2. Sambungkan ESP32 dan jalankan `uvx platformio run --target upload` dari folder ini.
3. Beri ESP32 alamat IP tetap di router.
4. Isi `LED_URL=http://<ip-esp32>` dan `LED_TOKEN=<token yang sama>` di berkas lingkungan node.
5. Periksa `http://<ip-esp32>/health` dari node.

Token dikirim tanpa enkripsi di LAN. Risikonya terbatas pada lampu palsu; pencatatan kehadiran tidak bergantung pada lampu.

## Status uji

CI hanya mengompilasi firmware. Perilaku pada perangkat asli (nyala lampu, sambung ulang Wi-Fi) belum diuji.
