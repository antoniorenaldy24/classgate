# Uji beban

Pemilik: ST. ID tugas: ST-17. Rujukan: SSOT §14 (NF-02, NF-03), TC-29.

Hanya untuk hub uji dengan basis data kosong. Locust tidak menjadi dependensi proyek.

```bash
export SIM_PASSWORD='<sandi acak minimal 12 karakter>'
# Jam pelajaran pertama harus sudah lewat supaya layar guru berisi sesi.
uv run --all-packages python -m tools.sim.school --classes 30 --first-lesson 07:00
HUB_CA=infra/secrets/ca/hub-ca.crt uv run --all-packages --with locust \
  locust -f tests/load/locustfile.py --headless -u 90 -r 15 -t 60s --host https://hub.sekolah.lan
```

Kode keluar 0 berarti galat ≤ 1% dan p95 halaman guru ≤ 2 s. Folder ini diabaikan oleh pytest.
Uji offline 8 jam (TC-34) ada di `tests/test_reliability.py`.
