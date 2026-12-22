# VM node

Pemilik: ST. ID tugas: ST-01. Rujukan: SSOT §4.2, §12.1.

> Skrip sudah ditulis tetapi belum dijalankan di PC TU. Kriteria ST-01 baru terpenuhi setelah bagian "Bukti" diisi.

## 1. Buat VM di VMware Workstation

1. **Virtual Network Editor** (sebagai Administrator): VMnet0 → *Bridged* → NIC `Ethernet`. Jangan memakai NAT.
2. VM baru `vm-node-x1`: Ubuntu Server 24.04 LTS, 6 vCPU, 8 GB RAM, disk 100 GB di SSD SATA, vNIC1 ke VMnet0.
3. Saat memasang Ubuntu: aktifkan OpenSSH, tanpa LVM terenkripsi (VM harus menyala tanpa sandi).
4. Matikan *snapshot* otomatis dan *suspend* VM: berkas `.vmem`/`.vmss` memuat isi memori, termasuk frame kamera (INV-01).
   Tambahkan ke berkas `.vmx`: `mainMem.useNamedFile = "FALSE"`.
5. Minta Admin TI membuat reservasi DHCP untuk alamat MAC vNIC1.

vNIC2 ke `Lan Local` hanya dibuat bila jalur cadangan kamera B2 dipakai.

## 2. Siapkan Ubuntu

```bash
curl -fsSLO https://raw.githubusercontent.com/antoniorenaldy24/classgate/develop/infra/vm/provision-node.sh
less provision-node.sh
sudo bash provision-node.sh node-x1 192.168.1.0/24
```

Lanjutkan dengan [docs/runbooks/node.md](../../docs/runbooks/node.md).

## 3. Menyala tanpa login

1. VMware Workstation → *File* → *Configure Auto Start VMs* → centang `vm-node-x1`.
2. `services.msc` → **VMware Autostart Service** → *Automatic*, masuk sebagai akun yang memiliki VM.
3. BIOS PC TU: *Restore on AC Power Loss* → *Power On*. Windows: nonaktifkan *Sleep* dan *Fast Startup*.

## Bukti

| Pemeriksaan | Perintah | Lulus | Hasil |
|---|---|---|---|
| PC TU dinyalakan ulang, tidak ada yang login | `systemctl is-active classgate-node` lewat SSH | `active` | belum diuji |
| Selisih jam | `chronyc tracking` | < 100 ms | belum diuji |
