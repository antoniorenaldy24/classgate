# Trello MCP untuk AI agent

Tujuan: menghubungkan AI agent anggota tim ke board Trello ClassGate agar agent dapat membaca kartu dan memindahkan kartu sesuai status pekerjaan.

Pemilik: RPL. ID tugas: J-00. Rujukan: SSOT §16.4, TASKS J-00, dan dokumentasi resmi [Trello MCP](https://github.com/atlassian/trello-mcp-server).

## Board dan status

Board: **ClassGate**.

| List | Arti |
|---|---|
| `Task` | Belum dikerjakan. |
| `In Progress` | Sedang dikerjakan. |
| `Review` | Opsional; sedang ditinjau rekan. |
| `Done` | Perubahan sudah ada di `develop` dan bukti sudah dipasang. |

Tidak ada list `Released`; rilis ke `main` tetap mengikuti milestone di SSOT §16.8. Tidak ada kewajiban PR atau review sebelum kartu ke `Done`, tetapi kartu tidak boleh masuk `Done` sebelum komentar bukti dan lampiran screenshot/log terminal ada. Jika bukti tidak dapat dilampirkan, biarkan kartu di `Review` dan berikan teks bukti kepada manusia.

## Prasyarat akses

- Setiap anggota memakai akun Trello masing-masing.
- Anggota harus dapat mengakses board **ClassGate** dan workspace yang memuat board tersebut.
- MCP Trello memilih **satu workspace per koneksi**. Jika workspace juga memuat board lain yang tidak ingin dibagikan, pindahkan `ClassGate` ke workspace khusus atau periksa kembali keanggotaan workspace sebelum memberi akses.
- Jangan berbagi API key, token, atau file kredensial pribadi. MCP resmi memakai OAuth 2.0.

## Menghubungkan MCP

1. Di AI client, buka pengaturan **MCP**, **Connectors**, atau **Tools**, lalu tambahkan remote MCP server:
   ```text
   https://mcp.trello.com/v1
   ```
2. Mulai alur koneksi. Login dengan akun Trello masing-masing dan setujui OAuth.
3. Pilih workspace yang memuat board `ClassGate`.
4. Beri izin **Read** dan **Write**. Izin **Search** opsional.
5. Uji dengan meminta agent menampilkan kartu di board `ClassGate` atau mencari kartu berjudul `[SC-05]`.

Jika menggunakan klien berikut, ikuti petunjuk resminya:

- ChatGPT/Claude: tambahkan konektor Trello dari direktori konektor.
- Cursor: tambahkan server MCP lewat pengaturan MCP Cursor atau tautan dari halaman [Trello MCP](https://trello.com/mcp).
- VS Code/Copilot: tambahkan server MCP lewat pengaturan MCP VS Code.
- Gemini CLI: tambahkan server MCP lewat konfigurasi MCP Gemini CLI.
- Klien lain: gunakan URL server di atas jika klien mendukung remote MCP dan OAuth.

Trello MCP tersedia untuk semua paket Trello dan tidak memerlukan paket berbayar. Akses dapat dicabut kapan saja dari pengaturan konektor/akun Trello. MCP mengikuti izin akun Trello pengguna dan tidak mendukung penghapusan permanen; agent tetap bisa mengarsipkan kartu, jadi jangan meminta agent mengarsipkan kartu tanpa alasan.

## Mengaktifkan pemindahan kartu

MCP hanya menyediakan kemampuan membaca dan menulis; agent tidak otomatis tahu kapan harus memindahkan kartu. Tempel isi [prompt Trello agent](../prompts/trello-agent.md) ke custom instructions/agent rules masing-masing. Aturan yang sama sudah diringkas di `AGENTS.md` (dan salinannya, `CLAUDE.md`) agar berlaku untuk semua agent di repo.

Agent tidak perlu menunggu PR. Beri tahu agent saat perubahan sudah di-push ke `develop` atau di-merge, agar status kartu tidak ditebak. Bukti dan kualitas kartu dicek manusia; komentar "verifikasi manusia" hanya ditulis pemilik task.

Opsional, pasang skill agent resmi agar pemanggilan tool MCP lebih konsisten:

```bash
npx skills install atlassian/trello-mcp-server
```

Untuk otomatisasi penuh berdasarkan event GitHub, gunakan workflow terpisah dengan token Trello sebagai secret dan aturan fork PR yang ketat. Itu bukan bagian dari panduan ini; jangan menaruh token Trello di repo atau prompt.
