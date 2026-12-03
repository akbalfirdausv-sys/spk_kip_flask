# Sistem Pendukung Keputusan Seleksi Beasiswa KIP Kuliah Menggunakan Metode Fuzzy Mamdani dengan Model Seleksi Dua Tahap

Aplikasi web berbasis **Python Flask + SQLite** untuk membantu admin perguruan tinggi mengevaluasi kelayakan ekonomi dan memeringkat prioritas penerima **Beasiswa KIP Kuliah** secara objektif, terukur, dan dapat diaudit.

> **Penafian:** Aplikasi ini merupakan sistem pendukung keputusan (alat bantu rekomendasi), bukan pengganti mekanisme resmi penetapan penerima KIP Kuliah.

---

## 1. Definisi Kriteria & Model Penilaian Dua Tahap
- **C1 (Penghasilan per Kapita):** $\frac{\text{Penghasilan Total Orang Tua per Bulan}}{\text{Jumlah Seluruh Anggota Keluarga yang Dibiayai}}$ (Rp/bulan).
- **C2 (Jumlah Tanggungan):** Jumlah seluruh anggota keluarga yang menjadi tanggungan finansial orang tua, termasuk mahasiswa pendaftar ($\ge 1$).
- **Tahap 1 (Fuzzy Mamdani):** Fuzzifikasi C1 & C2, tepat 9 aturan IF–THEN, operator AND & implikasi **MIN**, agregasi **MAX** pada 1001 titik ($0\text{–}100$, resolusi `0,1`), dan defuzzifikasi **Centroid**. Ambang lolos ekonomi: **$E \ge 60$**.
- **Tahap 2 (Pemeringkatan):** $S_{IPK} = (\text{IPK}/4{,}00)\times 100$, $S_P = 0{,}7 S_{IPK} + 0{,}3 S_{Prestasi}$, $S_{Akhir} = 0{,}7E + 0{,}3S_P$ (hanya untuk $E \ge 60$). Nilai seri pada batas kuota ditangani melalui keputusan eksplisit admin yang diaudit.

---

## 2. Sinkronisasi ORM, Backup, & Migrasi Database (`models/migration.py`)
- **Urutan Startup:** `run_sqlite_migration()` berjalan **sebelum** `db.create_all()`.
- **Backup Sebelum DDL:** Jika database SQLite lama membutuhkan migrasi, salinan backup (`.bak_YYYYMMDD_HHMMSS_ffffff`) dibuat dan diverifikasi dengan `PRAGMA integrity_check` terlebih dahulu. Jika backup gagal, migrasi dibatalkan dan database asli tidak berubah.
- **Cakupan Penuh 8 Tabel ORM:** `EXPECTED_COLUMNS` mencakup 100% kolom non-PK pada seluruh 8 tabel ORM (`users`, `mahasiswa`, `prestasi`, `kriteria`, `pengaturan_seleksi`, `versi_seleksi`, `hasil_seleksi`, `detail_perhitungan`), ditambah 2 tabel arsip internal. Migrasi membuat 17 index, memperbaiki constraint unik lama `hasil_seleksi`, serta memeriksa `PRAGMA integrity_check` dan `PRAGMA foreign_key_check` sebelum commit.

---


- **Arsip Data Legacy:** Baris yang tidak dapat dipetakan (misalnya `detail_perhitungan` tanpa `hasil_id` valid atau `prestasi` tanpa `mahasiswa_id` valid) disimpan utuh pada `legacy_unmapped_records`. Nilai FK yatim pada relasi nullable disimpan bersama snapshot baris di `legacy_unmapped_references` sebelum FK aktif dibersihkan. Jika `hasil_seleksi.versi_id` wajib menunjuk versi yang hilang, migrasi mengarsipkan relasi aslinya dan membuat placeholder versi dengan `metadata_lengkap=0` serta ID yang sama; sistem tidak mengarang identitas periode atau parameter historis.

## 3. Instalasi, Menjalankan Aplikasi, & Pengujian
```bash
cp .env.example .env
# Isi SECRET_KEY (minimal 32 karakter, >= 10 karakter unik untuk produksi):
# python -c "import secrets; print(secrets.token_hex(32))"
python -m venv venv
# Windows: venv\Scripts\activate | Linux/macOS: source venv/bin/activate
pip install -r requirements.txt
python scripts/init_db.py
python scripts/create_admin.py --username admin --nama "Admin KIP"
# Password dimasukkan melalui prompt tersembunyi (minimal 12 karakter)
pytest -v
python app.py
```

## 4. Catatan Hardening V13 Candidate
- Backup SQLite memakai Online Backup API dengan penutupan koneksi dan pembersihan file parsial pada seluruh jalur kegagalan.
- Pembatasan percobaan login membersihkan catatan kedaluwarsa dan membatasi jumlah kunci dalam memori.
- Validasi input Fuzzy Mamdani menolak nilai non-finite, jumlah tanggungan tidak valid, dan resolusi universe kurang dari dua titik.
- Skor prestasi selalu diturunkan dari matriks resmi tingkat/peringkat, bukan mempercayai nilai cache pada database.
- Validasi skor IPK, prestasi, ekonomi, skor akhir, dan kuota menolak nilai non-finite atau di luar domain.
- Upload bukti dibersihkan jika penyimpanan database gagal; penghapusan bukti dilakukan setelah transaksi database berhasil.
- Pembuatan akun admin meminta password melalui prompt tersembunyi, meminta konfirmasi, dan mensyaratkan minimal 12 karakter.
- Algoritma 9 aturan, ambang ekonomi, matriks skor, dan bobot seleksi dua tahap tidak diubah.
