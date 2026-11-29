# Aplikasi Web Bengkel Sekolah — SMK INDUSTRI NASIONAL 1

Aplikasi web manajemen bengkel sekolah berbasis Python + SQLite (tanpa dependensi eksternal) untuk:
1. **Inventaris Barang Bengkel** (stok, kondisi, lokasi, peminjaman & pengembalian alat)
2. **Penyimpanan Dokumen Administrasi** (upload, kategori, pencarian, unduh dokumen)
3. **Pemberian Tugas & Soal** (integrasi link Google Drive, Google Form, lampiran file, dan waktu jatuh tempo)
4. **Pengumpulan Tugas & Penilaian** (upload file / link Google Drive / konfirmasi GForm, deteksi otomatis tepat waktu vs terlambat, serta penilaian oleh Admin/Guru)
5. **Login Khusus Admin** (autentikasi sesi aman untuk Guru / Kepala Bengkel)

## Akun Admin Default
- **Username:** `admin`
- **Password:** `smkindustri1`

> Ubah `ADMIN_USERNAME` dan `ADMIN_PASSWORD` di environment variable hosting sebelum dipakai resmi.

---

## Cara Deploy Online Permanen (Gratis via Render + GitHub)

1. **Upload folder `bengkel-smk` ke GitHub**
   - Buat repository baru di [GitHub](https://github.com/new), misalnya `bengkel-smk-industri-1`.
   - Upload seluruh isi folder `bengkel-smk` ke repository tersebut.

2. **Deploy di Render.com**
   - Daftar / masuk ke [Render](https://render.com) menggunakan akun GitHub Anda.
   - Klik **New +** → **Web Service** → pilih repository `bengkel-smk-industri-1`.
   - Pastikan pengaturan:
     - **Runtime:** `Python 3`
     - **Build Command:** *(kosongkan atau isi `echo ok`)*
     - **Start Command:** `python app.py`
   - Pada bagian **Environment Variables**, tambahkan (atau sesuaikan):
     - `ADMIN_USERNAME` = `admin`
     - `ADMIN_PASSWORD` = *(password admin pilihan Anda)*
   - Klik **Create Web Service**.
   - Tunggu ~1–2 menit hingga status **Live**, lalu Render akan memberikan link publik seperti `https://bengkel-smk-industri-1.onrender.com` yang bisa langsung dibagikan ke guru dan siswa.

> **Catatan Penyimpanan Data:** Pada hosting gratis Render, filesystem lokal akan ter-reset jika layanan restart/redeploy. Untuk pemakaian jangka panjang agar file upload & database SQLite tetap aman, gunakan fitur **Persistent Disk** di Render (pasang di folder `/opt/render/project/src/data` dan `uploads`) atau jalankan di VPS sekolah.

---

## Cara Menjalankan di Komputer Lokal
```bash
python app.py
```
Buka browser dan akses `http://localhost:8000`.
