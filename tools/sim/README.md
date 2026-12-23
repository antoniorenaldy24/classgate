# Simulator

Pemilik: ST. ID tugas: ST-12. Rujukan: SSOT §5.1, §7.

Semua data buatan. Jangan arahkan ke hub produksi.

## Sekolah dan node simulasi

Isi basis data hub yang sudah dimigrasi tetapi masih kosong, jalankan hub, lalu jalankan node:

```bash
export SIM_PASSWORD='<sandi acak minimal 12 karakter>'
uv run --all-packages python -m tools.sim.school --classes 30
uv run --all-packages python -m tools.sim.node_sim --hub http://127.0.0.1:8000 --nodes 30 --seconds 60
```

Node memakai kode penyimpanan, tanda tangan, dan sinkronisasi yang asli; hanya kamera yang diganti.
Kunci dan `node.db` disimpan di `var/sim/` (tidak masuk Git). Hapus folder itu bila basis data hub dibuat ulang.
Kode keluar 0 berarti semua node terdaftar dan tidak ada event tertunda.

Putar skenario emas (di `kls-x1`, digeser ke tanggal hari ini):

```bash
uv run --all-packages python -m tools.sim.node_sim --scenario tc19-k2-inheritance
```

## Kamera RTSP

```bash
cd tools/sim/rtsp_sim
VIDEO=/path/video.mp4 docker compose up
```

Lalu isi `CAMERA_RTSP_URL=rtsp://127.0.0.1:8554/kelas` di node.
