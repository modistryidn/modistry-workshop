# ModistryIDN — Workshop Management System

**Ghoib by Modistry** · Sistem manajemen inspeksi & servis bengkel modifikasi mobil.

Aplikasi web untuk mendigitalkan alur kerja bengkel dari kendaraan masuk → inspeksi →
tanda tangan laporan → progress foto → invoice → arsip. Dibuat untuk dipakai bersama
oleh seluruh staf dari **HP maupun komputer** dalam satu jaringan Wi-Fi yang sama.

---

## 1. Apa yang dibutuhkan

- Sebuah komputer/laptop (Mac atau Windows) sebagai **server utama** — komputer ini yang
  menyimpan semua data dan harus menyala selama jam kerja.
- **Python 3** sudah terpasang (Mac biasanya sudah ada bawaan).
- Semua HP/komputer staf terhubung ke **Wi-Fi yang sama** dengan komputer server.

Tidak perlu internet, tidak perlu instalasi tambahan, tidak ada biaya hosting.

---

## 2. Cara menjalankan (di komputer server)

### Cara mudah (Mac)
Klik dua kali file **`Start-Modistry.command`**.
(Pertama kali, macOS mungkin menolak — klik kanan filenya → **Open** → **Open**.)

### Cara manual (Mac / Windows / Linux)
Buka Terminal / Command Prompt di folder ini, lalu jalankan:

```bash
python3 server.py
```

Setelah jalan, akan muncul tulisan seperti ini:

```
  On this computer : http://localhost:8000
  On staff phones  : http://192.168.1.10:8000   (same Wi-Fi)
```

> **Biarkan jendela Terminal ini tetap terbuka** selama aplikasi dipakai.
> Menutupnya = mematikan aplikasi.

---

## 3. Cara membuka dari HP staf

1. Pastikan HP terhubung ke **Wi-Fi yang sama** dengan komputer server.
2. Buka browser (Chrome/Safari), ketik alamat yang muncul di baris **"On staff phones"**,
   misalnya `http://192.168.1.10:8000`.
3. (Opsional) Simpan ke layar utama / bookmark agar mudah dibuka lagi.

> **Tidak bisa terbuka dari HP?** Biasanya karena firewall komputer server memblokir koneksi
> masuk. Di Mac: **System Settings → Network → Firewall** → izinkan koneksi untuk Python,
> atau matikan firewall sementara saat di bengkel.

---

## 4. Login default

| Username | Password   | Hak akses                                            |
|----------|------------|------------------------------------------------------|
| `admin`  | `modistry` | **Admin** — bisa input, ubah, hapus, upload semua    |
| `viewer` | `viewer`   | **Viewer** — hanya bisa melihat (untuk customer/staf)|

> **Penting:** ganti password default sebelum dipakai serius. Lihat bagian *Keamanan* di bawah.

---

## 5. Alur kerja (3 bagian utama)

### Bagian 1 — Intake & Inspeksi  (menu **Intake Baru**)
Form pendataan mobil masuk: data customer, data kendaraan, foto exterior (min 3),
foto interior (min 2), foto before-service (min 1), checklist inspeksi exterior &
interior, lingkup pekerjaan, teknisi, estimasi waktu & biaya.
Setelah disimpan, sistem otomatis membuat **ID unik** (contoh: `MDY-260621-001`).

### Bagian 2 — Database  (menu **Database**)
Daftar semua kendaraan & customer. Bisa **cari** (nama/plat/merk/ID),
**filter** (status, teknisi, rentang tanggal), **urutkan**, lihat **Detail**, atau **Hapus**.

### Bagian 3 — Detail per Customer  (klik salah satu baris di Database)
Tiga tab pengelolaan:
- **Inspeksi & Laporan** — semua data + foto kondisi masuk. Tombol **Cetak Laporan (PDF)**,
  lalu **Upload Laporan TTD** (setelah ditandatangani customer & pihak Modistry).
- **Progress & Foto** — tambah update foto pengerjaan (caption, tanggal, teknisi); galeri kronologis.
- **Invoice & Selesai** — upload invoice final (otomatis menandai *Selesai*), tanggal selesai,
  cetak ringkasan, arsip.

**Status otomatis:** `Menunggu TTD` → (upload laporan TTD) → `Dikerjakan` → (upload invoice) → `Selesai`.

---

## 6. Mencetak laporan jadi PDF

Di tab **Inspeksi & Laporan**, klik **Cetak Laporan (PDF)**. Akan muncul dialog cetak browser —
pilih tujuan **"Save as PDF" / "Simpan sebagai PDF"**. Laporan berisi data lengkap +
kolom tanda tangan customer & pihak Modistry, siap diprint dan ditandatangani.

---

## 7. Backup data (penting!)

Semua data tersimpan **di komputer server**, di dalam folder aplikasi ini:

- **`modistry.db`** — seluruh data (customer, kendaraan, inspeksi, dll).
- **folder `uploads/`** — semua foto & dokumen PDF.

**Untuk backup:** salin kedua item di atas ke hard disk eksternal / cloud secara rutin
(misal tiap akhir minggu). **Untuk memulihkan:** kembalikan kedua item ke folder ini,
lalu jalankan ulang server.

Menu **Backup Data** di aplikasi juga menyediakan unduhan data teks (JSON) untuk arsip cepat.

---

## 8. Mengelola teknisi

Menu **Teknisi** → **+ Tambah** untuk menambah nama teknisi yang akan muncul di dropdown
form intake & progress. Teknisi yang sudah pernah dipakai akan **dinonaktifkan** (bukan
dihapus permanen) agar riwayat data tetap utuh.

---

## 9. Keamanan (ganti password default)

Login default mudah ditebak. Untuk mengganti, jalankan perintah berikut di folder aplikasi
(server sedang **mati**), ganti `PASSWORD_BARU`:

```bash
python3 - <<'PY'
import sqlite3, server
conn = sqlite3.connect("modistry.db")
ph, salt = server.hash_password("PASSWORD_BARU")   # ganti PASSWORD_BARU
conn.execute("UPDATE users SET password_hash=?, salt=? WHERE username='admin'", (ph, salt))
conn.commit(); conn.close()
print("Password admin berhasil diganti.")
PY
```

Catatan keamanan:
- Aplikasi ini dirancang untuk **jaringan lokal bengkel (Wi-Fi internal)**, bukan untuk
  dipasang langsung di internet publik.
- Ganti juga / nonaktifkan akun `viewer` bila tidak dipakai.

---

## 10. Pemecahan masalah singkat

| Masalah | Solusi |
|---|---|
| Port 8000 sudah dipakai | Jalankan dengan port lain: `PORT=8080 python3 server.py` |
| HP tidak bisa konek | Cek Wi-Fi sama + firewall komputer server (lihat bagian 3) |
| Foto gagal upload | Pastikan format **JPG/PNG/PDF** dan ukuran **≤ 10 MB** per file |
| Lupa password admin | Pakai perintah ganti password di bagian 9 |
| Ingin mulai dari nol | Matikan server, hapus `modistry.db` & isi folder `uploads/`, jalankan lagi |

---

## 11. Rincian teknis (untuk developer)

- **Backend:** `server.py` — Python **standard library saja** (tanpa `pip install`).
  `http.server` (multi-thread) + **SQLite** + penyimpanan file di disk. Auth berbasis
  cookie session (PBKDF2-SHA256), peran `admin`/`viewer`.
- **Frontend:** `static/` — HTML/CSS/JS vanilla (tanpa build step). Tema gelap/terang,
  responsif (HP & desktop), lightbox foto, laporan cetak via print engine browser.
- **Database:** tabel `customers`, `vehicles`, `intakes`, `uploads`, `technicians`, `users`,
  `sessions` dengan relasi & cascade delete.
- **API:** REST JSON di bawah `/api/...` (lihat `_handle_api` di `server.py`).
- **ID intake:** format `MDY-YYMMDD-NNN`, berurutan per tanggal masuk.

Struktur folder:

```
modistry-workshop/
├── server.py              # backend (jalankan ini)
├── Start-Modistry.command # peluncur klik-dua-kali (Mac)
├── README.md
├── modistry.db            # dibuat otomatis saat pertama jalan
├── uploads/               # foto & PDF (dibuat otomatis)
└── static/
    ├── index.html
    ├── styles.css
    └── app.js
```
