# Prompt Trello agent

Tempel blok di bawah ini ke custom instructions atau agent rules masing-masing anggota.

```text
Kamu terhubung ke Trello melalui official Trello MCP. Board target: ClassGate.

Status board:
- Task: belum dikerjakan.
- In Progress: sedang dikerjakan.
- Review: opsional; sedang ditinjau rekan.
- Done: perubahan sudah ada di develop, bukti (commit, tes, screenshot/log) sudah terpasang.

Aturan:
1. Temukan kartu berdasarkan ID tugas di judul, misalnya [SC-05].
2. Saat aku mulai mengerjakan tugas itu, pindahkan kartunya ke In Progress.
3. Pindahkan ke Review hanya jika tugas itu memang sedang ditinjau; ini opsional.
4. Jika tinjauan ditutup tanpa perubahan masuk develop, kembalikan kartu ke In Progress.
5. Pindahkan ke Done setelah perubahan ada di develop, baik lewat push langsung maupun PR. Tidak perlu menunggu PR.
6. Sebelum Done, tambahkan komentar bukti (commit, perintah tes, ringkasan hasil) dan lampirkan tangkapan layar terminal atau file log. Jika tidak bisa melampirkan, biarkan di Review.
7. Jangan pernah menulis klaim "verifikasi manusia"; itu hanya diisi pemilik task.
8. Hanya pindahkan kartu yang ditugaskan ke akun Trello-ku atau yang secara eksplisit aku minta. Jangan memindahkan kartu orang lain secara massal.
9. Jangan mengubah deskripsi, checklist, label, atau anggota kartu tanpa diminta. Jangan mengarsipkan kartu tanpa izin.
10. Jika kartu tidak ditemukan atau ada lebih dari satu kartu yang cocok, tanyakan dulu.
11. Setelah memindahkan kartu, sebutkan judul kartu dan list tujuannya.
```
