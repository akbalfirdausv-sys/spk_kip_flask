import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

try:
    from models.migration import (
        EXPECTED_TABLES_DDL,
        EXPECTED_COLUMNS,
        run_sqlite_migration,
        _get_table_columns,
        _existing_tables,
    )
except ImportError:
    # Tes migrasi SQLite berdiri sendiri dan tetap dapat dijalankan tanpa
    # mengimpor models/__init__.py yang membutuhkan Flask-SQLAlchemy.
    import importlib.util
    _migration_path = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "models", "migration.py")
    )
    _spec = importlib.util.spec_from_file_location("migration_standalone", _migration_path)
    _mod = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_mod)
    EXPECTED_TABLES_DDL = _mod.EXPECTED_TABLES_DDL
    EXPECTED_COLUMNS = _mod.EXPECTED_COLUMNS
    run_sqlite_migration = _mod.run_sqlite_migration
    _get_table_columns = _mod._get_table_columns
    _existing_tables = _mod._existing_tables


class TestDatabaseMigrationAndBackup(unittest.TestCase):
    def test_new_empty_database_creation_and_idempotency(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "new_spk.db")
            uri = f"sqlite:///{db_path}"

            res1 = run_sqlite_migration(uri)
            self.assertTrue(res1["migrated"])
            self.assertEqual(res1["backup_created"], "")  # Tidak perlu backup untuk DB baru kosong

            conn = sqlite3.connect(db_path)
            tables = _existing_tables(conn)
            for tbl in EXPECTED_TABLES_DDL:
                self.assertIn(tbl, tables)
            for tbl, col_defs in EXPECTED_COLUMNS.items():
                cols = _get_table_columns(conn, tbl)
                for col_name, _ in col_defs:
                    self.assertIn(col_name, cols)
            conn.close()

            # Migrasi kedua: idempoten, tidak melakukan perubahan atau backup baru
            res2 = run_sqlite_migration(uri)
            self.assertFalse(res2["migrated"])
            self.assertEqual(res2["backup_created"], "")

    def test_legacy_database_missing_created_updated_at_and_orphan_history(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "legacy.db")
            conn = sqlite3.connect(db_path)
            conn.executescript("""
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY, username VARCHAR(80) UNIQUE NOT NULL,
                    password_hash VARCHAR(256) NOT NULL
                );
                CREATE TABLE mahasiswa (
                    id INTEGER PRIMARY KEY, nim VARCHAR(30) UNIQUE NOT NULL, nama VARCHAR(120) NOT NULL,
                    fakultas VARCHAR(100) NOT NULL, prodi VARCHAR(100) NOT NULL,
                    penghasilan_total FLOAT NOT NULL, jumlah_tanggungan INTEGER NOT NULL, ipk FLOAT NOT NULL
                );
                CREATE TABLE prestasi (
                    id INTEGER PRIMARY KEY, mahasiswa_id INTEGER NOT NULL, bidang VARCHAR(120) NOT NULL,
                    tingkat VARCHAR(50) NOT NULL, peringkat VARCHAR(50) NOT NULL,
                    tanggal DATE NOT NULL, skor INTEGER NOT NULL
                );
                CREATE TABLE kriteria (
                    id INTEGER PRIMARY KEY, kode VARCHAR(20) UNIQUE NOT NULL,
                    nama VARCHAR(120) NOT NULL, parameter_json TEXT NOT NULL
                );
                CREATE TABLE pengaturan_seleksi (
                    id INTEGER PRIMARY KEY, tahun_akademik VARCHAR(30) NOT NULL,
                    semester VARCHAR(20) NOT NULL, kuota INTEGER NOT NULL, tanggal_seleksi DATE NOT NULL
                );
                CREATE TABLE hasil_seleksi (
                    id INTEGER PRIMARY KEY, pengaturan_id INTEGER, mahasiswa_id INTEGER,
                    nim_snapshot VARCHAR(30) NOT NULL, nama_snapshot VARCHAR(120) NOT NULL,
                    fakultas_snapshot VARCHAR(100) NOT NULL, prodi_snapshot VARCHAR(100) NOT NULL,
                    penghasilan_total_snapshot FLOAT NOT NULL, penghasilan_per_kapita_snapshot FLOAT NOT NULL,
                    jumlah_tanggungan_snapshot INTEGER NOT NULL, ipk_snapshot FLOAT NOT NULL,
                    skor_ipk FLOAT NOT NULL, skor_prestasi FLOAT NOT NULL, nilai_ekonomi FLOAT NOT NULL,
                    kategori_ekonomi VARCHAR(40) NOT NULL, lolos_ekonomi BOOLEAN NOT NULL,
                    skor_prioritas FLOAT NOT NULL, skor_akhir FLOAT NOT NULL,
                    kategori_prioritas VARCHAR(40) NOT NULL, peringkat INTEGER, status_penerimaan VARCHAR(50) NOT NULL
                );
                INSERT INTO mahasiswa (id, nim, nama, fakultas, prodi, penghasilan_total, jumlah_tanggungan, ipk)
                VALUES (7, '2020007', 'Siti Lama', 'FT', 'TI', 1200000, 4, 3.65);
                INSERT INTO prestasi (id, mahasiswa_id, bidang, tingkat, peringkat, tanggal, skor)
                VALUES (11, 7, 'Lomba Catur', 'Provinsi', 'Juara 1', '2024-05-01', 50);
                INSERT INTO pengaturan_seleksi (id, tahun_akademik, semester, kuota, tanggal_seleksi)
                VALUES (3, '2024/2025', 'Ganjil', 5, '2024-09-01');
                -- Baris 1 punya pengaturan_id=3, Baris 2 orphan (pengaturan_id=999 tidak ada)
                INSERT INTO hasil_seleksi VALUES (15, 3, 7, '2020007', 'Siti Lama', 'FT', 'TI', 1200000, 300000, 4, 3.65, 91.25, 50, 90.0, 'Sangat Layak', 1, 78.88, 86.66, 'Sangat Layak', 1, 'Penerima');
                INSERT INTO hasil_seleksi VALUES (16, 999, 7, '2020007', 'Siti Lama', 'FT', 'TI', 1200000, 300000, 4, 3.65, 91.25, 0, 90.0, 'Sangat Layak', 1, 63.88, 82.16, 'Sangat Layak', 1, 'Penerima');
            """)
            conn.commit()
            conn.close()

            uri = f"sqlite:///{db_path}"
            res = run_sqlite_migration(uri)
            self.assertTrue(res["migrated"])
            self.assertEqual(res["migrated_groups"], 2)
            backup_path = res["backup_created"]
            self.assertTrue(os.path.exists(backup_path))

            # Verifikasi backup merekam kondisi SEBELUM migrasi (belum punya created_at/versi_seleksi)
            b_conn = sqlite3.connect(backup_path)
            self.assertNotIn("versi_seleksi", _existing_tables(b_conn))
            self.assertNotIn("created_at", _get_table_columns(b_conn, "mahasiswa"))
            b_conn.close()

            # Verifikasi DB termigrasi punya semua kolom & data/ID lama utuh
            conn = sqlite3.connect(db_path)
            self.assertIn("created_at", _get_table_columns(conn, "mahasiswa"))
            self.assertIn("updated_at", _get_table_columns(conn, "mahasiswa"))
            self.assertIn("created_at", _get_table_columns(conn, "prestasi"))
            m_row = conn.execute("SELECT id, nim, is_active FROM mahasiswa WHERE id=7").fetchone()
            self.assertEqual(m_row, (7, "2020007", 1))
            p_row = conn.execute("SELECT id, bidang FROM prestasi WHERE id=11").fetchone()
            self.assertEqual(p_row, (11, "Lomba Catur"))

            # Baris 15 terhubung ke versi 2024/2025 Ganjil; baris 16 (orphan) ditandai tidak tersedia (tidak dikarang)
            h15 = conn.execute(
                "SELECT v.tahun_akademik_snapshot, v.metadata_lengkap FROM hasil_seleksi h JOIN versi_seleksi v ON h.versi_id=v.id WHERE h.id=15"
            ).fetchone()
            self.assertEqual(h15, ("2024/2025", 1))
            h16 = conn.execute(
                "SELECT v.tahun_akademik_snapshot, v.metadata_lengkap FROM hasil_seleksi h JOIN versi_seleksi v ON h.versi_id=v.id WHERE h.id=16"
            ).fetchone()
            self.assertEqual(h16, ("Tidak Tersedia (Data Lama)", 0))
            conn.close()

            # Jalankan migrasi ulang -> idempoten
            res_again = run_sqlite_migration(uri)
            self.assertFalse(res_again["migrated"])

    def test_backup_failure_aborts_and_migration_failure_rolls_back(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "protect.db")
            conn = sqlite3.connect(db_path)
            conn.execute("CREATE TABLE mahasiswa (id INTEGER PRIMARY KEY, nim VARCHAR(30) NOT NULL)")
            conn.execute("INSERT INTO mahasiswa VALUES (1, '2401001')")
            conn.commit()
            conn.close()

            def failing_backup(_path):
                raise IOError("Disk penuh saat backup")

            # 1. Backup gagal -> migrasi berhenti dan DB asli tidak berubah
            with self.assertRaises(RuntimeError):
                run_sqlite_migration(f"sqlite:///{db_path}", backup_fn=failing_backup)

            conn = sqlite3.connect(db_path)
            self.assertNotIn("versi_seleksi", _existing_tables(conn))
            self.assertEqual(conn.execute("SELECT nim FROM mahasiswa WHERE id=1").fetchone()[0], "2401001")
            conn.close()

            # 2. Migrasi gagal di tengah transaksi -> rollback, DB asli tetap kondisi lama & backup tersedia
            with self.assertRaises(RuntimeError):
                run_sqlite_migration(f"sqlite:///{db_path}", simulate_migration_error=True)

            conn = sqlite3.connect(db_path)
            self.assertNotIn("versi_seleksi", _existing_tables(conn))
            self.assertEqual(conn.execute("SELECT nim FROM mahasiswa WHERE id=1").fetchone()[0], "2401001")
            conn.close()
            backups = [f for f in os.listdir(tmpdir) if f.startswith("protect.db.bak_")]
            self.assertEqual(len(backups), 1)



    def test_multiple_legacy_rows_without_primary_key_or_id_are_archived_individually(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "legacy_null_ids.db")
            conn = sqlite3.connect(db_path)
            conn.executescript("""
                CREATE TABLE mahasiswa (
                    id INTEGER PRIMARY KEY, nim VARCHAR(30) UNIQUE NOT NULL, nama VARCHAR(120) NOT NULL,
                    fakultas VARCHAR(100) NOT NULL, prodi VARCHAR(100) NOT NULL,
                    penghasilan_total FLOAT NOT NULL, jumlah_tanggungan INTEGER NOT NULL, ipk FLOAT NOT NULL
                );
                CREATE TABLE prestasi (
                    id INTEGER, mahasiswa_id INTEGER, bidang VARCHAR(120), tingkat VARCHAR(50),
                    peringkat VARCHAR(50), tanggal DATE, skor INTEGER
                );
                INSERT INTO prestasi VALUES (NULL, 999, 'Lomba A', 'Nasional', 'Juara 1', '2025-01-01', 80);
                INSERT INTO prestasi VALUES (NULL, 998, 'Lomba B', 'Provinsi', 'Juara 2', '2025-02-01', 45);
            """)
            conn.commit()
            conn.close()

            result = run_sqlite_migration(f"sqlite:///{db_path}")
            self.assertTrue(result["migrated"])
            self.assertEqual(result["archived_records"], 2)

            conn = sqlite3.connect(db_path)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM prestasi").fetchone()[0], 0)
            archived = conn.execute(
                "SELECT data_asli_json FROM legacy_unmapped_records WHERE asal_tabel='prestasi' AND original_id IS NULL ORDER BY id"
            ).fetchall()
            self.assertEqual(len(archived), 2)
            self.assertIn("Lomba A", archived[0][0])
            self.assertIn("Lomba B", archived[1][0])
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            conn.close()

    def test_orphan_prestasi_archived_safely_and_rollback_on_error(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "orphan_prestasi.db")
            conn = sqlite3.connect(db_path)
            conn.executescript("""
                CREATE TABLE mahasiswa (
                    id INTEGER PRIMARY KEY, nim VARCHAR(30) UNIQUE NOT NULL, nama VARCHAR(120) NOT NULL,
                    fakultas VARCHAR(100) NOT NULL, prodi VARCHAR(100) NOT NULL,
                    penghasilan_total FLOAT NOT NULL, jumlah_tanggungan INTEGER NOT NULL, ipk FLOAT NOT NULL
                );
                CREATE TABLE prestasi (
                    id INTEGER PRIMARY KEY, mahasiswa_id INTEGER NOT NULL, bidang VARCHAR(120) NOT NULL,
                    tingkat VARCHAR(50) NOT NULL, peringkat VARCHAR(50) NOT NULL,
                    tanggal DATE NOT NULL, skor INTEGER NOT NULL
                );
                INSERT INTO prestasi VALUES (1, 999, 'Lomba', 'Nasional', 'Juara 1', '2025-01-01', 80);
            """)
            conn.commit()
            conn.close()

            # 1. Jika simulasi error terjadi di tengah transaksi, rollback mengembalikan DB ke kondisi semula
            with self.assertRaises(RuntimeError):
                run_sqlite_migration(f"sqlite:///{db_path}", simulate_migration_error=True)
            conn = sqlite3.connect(db_path)
            self.assertNotIn("legacy_unmapped_records", _existing_tables(conn))
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM prestasi").fetchone()[0], 1)
            conn.close()

            # 2. Migrasi normal mengarsipkan prestasi yatim tanpa menghapus data & 0 pelanggaran FK
            res = run_sqlite_migration(f"sqlite:///{db_path}")
            self.assertTrue(res["migrated"])
            self.assertEqual(res["archived_records"], 1)
            conn = sqlite3.connect(db_path)
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM prestasi").fetchone()[0], 0)
            arch = conn.execute("SELECT asal_tabel, original_id FROM legacy_unmapped_records").fetchone()
            self.assertEqual(arch, ("prestasi", 1))
            conn.close()

if __name__ == "__main__":
    unittest.main()
