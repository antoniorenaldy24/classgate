## Tugas

ID: `[XX-00]` · Kartu Trello: <tautan>

Ringkasan perubahan (2–3 kalimat):

## Kriteria terima (salin dari TASKS.md lalu centang)

- [ ] ...

## Cara validator memeriksa

Perintah yang dijalankan validator di mesinnya sendiri:

```bash
make check
# contoh: make demo-sync  /  pytest node/classgate_node/tests/test_sync.py -k offline
```

Hasil yang diharapkan:

## Dampak ke lab lain

- [ ] Tidak ada perubahan di luar path tugas
- [ ] Ada perubahan di luar path (jelaskan alasannya):
- [ ] Menyentuh `contracts/` atau `SSOT.md` (wajib label `contract-change` + ADR + persetujuan 3 orang)

## Invarian (SSOT §3) yang relevan dan sudah dicek

- [ ] INV-01 tidak ada citra/crop wajah yang ditulis ke disk
- [ ] INV-11 endpoint baru memakai RBAC
- [ ] INV-13 tidak ada rahasia/data asli
- [ ] Lainnya:

## Uji

- [ ] Uji otomatis ditambahkan/diperbarui
- [ ] TC C500 terkait (bila ada):

## Temuan untuk SSOT (opsional)

## Dibantu AI agent?

- [ ] Ya (alat: ) — saya sudah membaca dan memahami seluruh perubahan
- [ ] Tidak
