import ast
import importlib.util
import os
import shutil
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
    _spec = importlib.util.spec_from_file_location(
        "migration", os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "models", "migration.py"))
    )
    _mod = importlib.util.module_from_spec(_spec)
    _spec.loader.exec_module(_mod)
    EXPECTED_TABLES_DDL = _mod.EXPECTED_TABLES_DDL
    EXPECTED_COLUMNS = _mod.EXPECTED_COLUMNS
    run_sqlite_migration = _mod.run_sqlite_migration
    _get_table_columns = _mod._get_table_columns
    _existing_tables = _mod._existing_tables


def _parse_orm_schema():
    models_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "models", "models.py"))
    with open(models_path, encoding="utf-8") as f:
        tree = ast.parse(f.read())
    orm_tables = {}
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            tname = None
            cols = []
            for item in node.body:
                if isinstance(item, ast.Assign):
                    for t in item.targets:
                        if isinstance(t, ast.Name) and t.id == "__tablename__":
                            tname = ast.literal_eval(item.value)
                        elif isinstance(t, ast.Name) and isinstance(item.value, ast.Call):
                            func = item.value.func
                            if isinstance(func, ast.Attribute) and func.attr == "Column":
                                cols.append(t.id)
            if tname:
                orm_tables[tname] = cols
    return orm_tables


class TestSchemaSyncAndIntegrity(unittest.TestCase):
    def test_100_percent_orm_columns_covered_and_synced_with_sqlite(self):
        orm_tables = _parse_orm_schema()
        internal_tables = {"legacy_unmapped_references"}
        self.assertEqual(set(orm_tables.keys()) | internal_tables, set(EXPECTED_TABLES_DDL.keys()))

        # Pastikan TIDAK ADA satu pun kolom ORM yang terlewat dari EXPECTED_COLUMNS
        for tbl, orm_cols in orm_tables.items():
            mig_cols = {c[0] for c in EXPECTED_COLUMNS.get(tbl, [])}
            non_pk_orm = {c for c in orm_cols if c != "id"}
            missing = non_pk_orm - mig_cols
            self.assertEqual(missing, set(), f"Kolom ORM terlewat di EXPECTED_COLUMNS[{tbl}]: {missing}")

        # Uji pada fresh database: semua kolom, index, FK, dan integrity_check valid
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "fresh_sync.db")
            run_sqlite_migration(f"sqlite:///{db_path}")

            conn = sqlite3.connect(db_path)
            conn.execute("PRAGMA foreign_keys = ON")
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])

            for tbl, orm_cols in orm_tables.items():
                actual_cols = _get_table_columns(conn, tbl)
                self.assertTrue(set(orm_cols).issubset(actual_cols), f"Kolom SQLite kurang pada {tbl}")

            indexes = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'").fetchall()}
            self.assertIn("ix_hasil_seleksi_versi_id", indexes)
            self.assertIn("ix_detail_perhitungan_hasil_id", indexes)
            fk_hasil = {(r[3], r[2]) for r in conn.execute("PRAGMA foreign_key_list(hasil_seleksi)").fetchall()}
            self.assertIn(("versi_id", "versi_seleksi"), fk_hasil)
            self.assertIn(("pengaturan_id", "pengaturan_seleksi"), fk_hasil)
            self.assertIn(("mahasiswa_id", "mahasiswa"), fk_hasil)
            conn.close()

    def test_legacy_versi_seleksi_detail_perhitungan_and_unique_constraint_rebuild(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "legacy_v2.db")
            conn = sqlite3.connect(db_path)
            conn.executescript("""
                CREATE TABLE mahasiswa (
                    id INTEGER PRIMARY KEY, nim VARCHAR(30) UNIQUE NOT NULL, nama VARCHAR(120) NOT NULL,
                    fakultas VARCHAR(100) NOT NULL, prodi VARCHAR(100) NOT NULL,
                    penghasilan_total FLOAT NOT NULL, jumlah_tanggungan INTEGER NOT NULL, ipk FLOAT NOT NULL
                );
                CREATE TABLE pengaturan_seleksi (
                    id INTEGER PRIMARY KEY, tahun_akademik VARCHAR(30) NOT NULL,
                    semester VARCHAR(20) NOT NULL, kuota INTEGER NOT NULL, tanggal_seleksi DATE NOT NULL
                );
                -- Struktur lama versi_seleksi (kurang versi_ke, waktu_pelaksanaan, dijalankan_oleh, kuota_snapshot, dll.)
                CREATE TABLE versi_seleksi (
                    id INTEGER PRIMARY KEY, pengaturan_id INTEGER
                );
                -- Struktur lama hasil_seleksi dengan constraint unik lama (pengaturan_id, mahasiswa_id)
                CREATE TABLE hasil_seleksi (
                    id INTEGER PRIMARY KEY, pengaturan_id INTEGER, mahasiswa_id INTEGER,
                    nim_snapshot VARCHAR(30) NOT NULL, nama_snapshot VARCHAR(120) NOT NULL,
                    fakultas_snapshot VARCHAR(100) NOT NULL, prodi_snapshot VARCHAR(100) NOT NULL,
                    penghasilan_total_snapshot FLOAT NOT NULL, penghasilan_per_kapita_snapshot FLOAT NOT NULL,
                    jumlah_tanggungan_snapshot INTEGER NOT NULL, ipk_snapshot FLOAT NOT NULL,
                    skor_ipk FLOAT NOT NULL, skor_prestasi FLOAT NOT NULL, nilai_ekonomi FLOAT NOT NULL,
                    kategori_ekonomi VARCHAR(40) NOT NULL, lolos_ekonomi BOOLEAN NOT NULL,
                    skor_prioritas FLOAT NOT NULL, skor_akhir FLOAT NOT NULL,
                    kategori_prioritas VARCHAR(40) NOT NULL, peringkat INTEGER, status_penerimaan VARCHAR(50) NOT NULL,
                    UNIQUE (pengaturan_id, mahasiswa_id)
                );
                -- Struktur lama detail_perhitungan (hanya id dan bobot_rumus_json)
                CREATE TABLE detail_perhitungan (
                    id INTEGER PRIMARY KEY, bobot_rumus_json TEXT
                );
                INSERT INTO mahasiswa VALUES (3, '22003', 'Andi', 'FT', 'TI', 1000000, 4, 3.70);
                INSERT INTO pengaturan_seleksi VALUES (1, '2025/2026', 'Ganjil', 5, '2025-09-01');
                INSERT INTO versi_seleksi (id, pengaturan_id) VALUES (1, 1);
                INSERT INTO hasil_seleksi VALUES (9, 1, 3, '22003', 'Andi', 'FT', 'TI', 1000000, 250000, 4, 3.70, 92.5, 0, 90.0, 'Sangat Layak', 1, 64.75, 82.43, 'Sangat Layak', 1, 'Penerima');
                INSERT INTO detail_perhitungan VALUES (4, '{"skor_akhir": "0.7*E + 0.3*S_P"}');
            """)
            conn.commit()
            conn.close()

            res = run_sqlite_migration(f"sqlite:///{db_path}")
            self.assertTrue(res["migrated"])
            backup_path = res["backup_created"]
            self.assertTrue(os.path.exists(backup_path))

            orm_tables = _parse_orm_schema()
            conn = sqlite3.connect(db_path)
            conn.execute("PRAGMA foreign_keys = ON")
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])

            # Seluruh kolom ORM di versi_seleksi, detail_perhitungan, dan tabel lain tersedia
            for tbl, orm_cols in orm_tables.items():
                self.assertTrue(set(orm_cols).issubset(_get_table_columns(conn, tbl)), f"Kurang kolom pada {tbl}")

            # Hasil seleksi yang memiliki relasi tetap aktif dan utuh.
            self.assertEqual(conn.execute("SELECT id, nim_snapshot FROM hasil_seleksi WHERE id=9").fetchone(), (9, "22003"))

            # Detail legacy tanpa hasil_id tidak boleh diberi relasi palsu;
            # seluruh payload harus dipertahankan di tabel arsip.
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM detail_perhitungan WHERE id=4").fetchone()[0], 0)
            archived = conn.execute(
                "SELECT asal_tabel, original_id, data_asli_json FROM legacy_unmapped_records WHERE asal_tabel='detail_perhitungan' AND original_id=4"
            ).fetchone()
            self.assertIsNotNone(archived)
            self.assertEqual(archived[0:2], ("detail_perhitungan", 4))
            self.assertIn("0.7*E + 0.3*S_P", archived[2])

            # Uji pemulihan dari backup: salin backup kembali ke file baru & pastikan dapat dibaca
            restored = os.path.join(tmpdir, "restored.db")
            shutil.copy2(backup_path, restored)
            r_conn = sqlite3.connect(restored)
            self.assertEqual(r_conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(r_conn.execute("SELECT nim FROM mahasiswa WHERE id=3").fetchone()[0], "22003")
            r_conn.close()
            conn.close()



    def test_legacy_detail_perhitungan_without_hasil_id_archived_safely(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "legacy_no_hasil_id.db")
            conn = sqlite3.connect(db_path)
            conn.executescript("""
                CREATE TABLE detail_perhitungan (
                    id INTEGER PRIMARY KEY,
                    bobot_rumus_json TEXT
                );
                INSERT INTO detail_perhitungan VALUES (4, '{"skor_akhir": "0.7*E + 0.3*S_P"}');
            """)
            conn.commit()
            conn.close()

            res = run_sqlite_migration(f"sqlite:///{db_path}")
            self.assertTrue(res["migrated"])
            self.assertEqual(res["archived_records"], 1)

            conn = sqlite3.connect(db_path)
            conn.execute("PRAGMA foreign_keys = ON")
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])

            # Tabel aktif detail_perhitungan bersih dan sesuai ORM
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM detail_perhitungan").fetchone()[0], 0)
            # Data historis tersimpan utuh di legacy_unmapped_records dengan ID asli=4
            arch = conn.execute(
                "SELECT asal_tabel, original_id, data_asli_json FROM legacy_unmapped_records"
            ).fetchone()
            self.assertEqual(arch[0], "detail_perhitungan")
            self.assertEqual(arch[1], 4)
            self.assertIn("0.7*E + 0.3*S_P", arch[2])
            conn.close()

            # Idempoten: migrasi kedua tidak menggandakan data arsip
            res2 = run_sqlite_migration(f"sqlite:///{db_path}")
            self.assertFalse(res2["migrated"])
            conn = sqlite3.connect(db_path)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM legacy_unmapped_records").fetchone()[0], 1)
            conn.close()


    def test_complete_schema_with_foreign_key_orphan_triggers_repair(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "complete_with_orphan.db")
            uri = f"sqlite:///{db_path}"
            run_sqlite_migration(uri)

            # Simulasikan import eksternal yang memasukkan orphan saat FK dimatikan.
            conn = sqlite3.connect(db_path)
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute(
                "INSERT INTO prestasi (id, mahasiswa_id, bidang, tingkat, peringkat, tanggal, skor) "
                "VALUES (77, 9999, 'Kompetisi', 'Nasional', 'Juara 1', '2025-01-01', 80)"
            )
            conn.commit()
            self.assertTrue(conn.execute("PRAGMA foreign_key_check").fetchall())
            conn.close()

            # Skema sudah lengkap, tetapi pemeriksaan FK harus tetap memicu migrasi.
            result = run_sqlite_migration(uri)
            self.assertTrue(result["migrated"])
            self.assertEqual(result["archived_records"], 1)

            conn = sqlite3.connect(db_path)
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM prestasi WHERE id=77").fetchone()[0], 0)
            archived = conn.execute(
                "SELECT asal_tabel, original_id, data_asli_json FROM legacy_unmapped_records "
                "WHERE asal_tabel='prestasi' AND original_id=77"
            ).fetchone()
            self.assertIsNotNone(archived)
            self.assertEqual(archived[0:2], ("prestasi", 77))
            self.assertIn("9999", archived[2])
            conn.close()


    def test_orphan_required_versi_id_is_archived_and_repaired_with_incomplete_placeholder(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "orphan_required_versi_id.db")
            uri = f"sqlite:///{db_path}"
            run_sqlite_migration(uri)

            conn = sqlite3.connect(db_path)
            conn.execute("PRAGMA foreign_keys = OFF")
            conn.execute("""
                INSERT INTO hasil_seleksi (
                    id, pengaturan_id, versi_id, mahasiswa_id, nim_snapshot, nama_snapshot,
                    fakultas_snapshot, prodi_snapshot, penghasilan_total_snapshot,
                    penghasilan_per_kapita_snapshot, jumlah_tanggungan_snapshot, ipk_snapshot,
                    skor_ipk, skor_prestasi, nilai_ekonomi, kategori_ekonomi, lolos_ekonomi,
                    skor_prioritas, skor_akhir, kategori_prioritas, status_penerimaan
                ) VALUES (
                    811, NULL, 9811, NULL, 'NIM-HIST', 'Nama Historis', 'FT', 'TI',
                    1200000, 300000, 4, 3.6, 90, 20, 70, 'Layak', 1,
                    69, 69.3, 'Layak', 'Cadangan'
                )
            """)
            conn.commit()
            self.assertTrue(conn.execute("PRAGMA foreign_key_check").fetchall())
            conn.close()

            result = run_sqlite_migration(uri)
            self.assertTrue(result["migrated"])

            conn = sqlite3.connect(db_path)
            conn.execute("PRAGMA foreign_keys = ON")
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(
                conn.execute("SELECT versi_id, nama_snapshot, skor_akhir FROM hasil_seleksi WHERE id=811").fetchone(),
                (9811, "Nama Historis", 69.3),
            )
            placeholder = conn.execute(
                "SELECT id, metadata_lengkap, tahun_akademik_snapshot, catatan_versi FROM versi_seleksi WHERE id=9811"
            ).fetchone()
            self.assertEqual(placeholder[0:3], (9811, 0, "Tidak Tersedia (Data Lama)"))
            self.assertIn("tidak ditemukan", placeholder[3])
            archived = conn.execute(
                """SELECT asal_tabel, record_id, nama_kolom, nilai_referensi_asli, data_record_asli_json
                   FROM legacy_unmapped_references
                   WHERE asal_tabel='hasil_seleksi' AND record_id=811 AND nama_kolom='versi_id'"""
            ).fetchone()
            self.assertIsNotNone(archived)
            self.assertEqual(archived[:4], ("hasil_seleksi", 811, "versi_id", "9811"))
            self.assertIn('"versi_id": 9811', archived[4])
            self.assertIn('"nama_snapshot": "Nama Historis"', archived[4])
            conn.close()

            # Pengulangan migrasi tidak membuat placeholder/arsip duplikat.
            second = run_sqlite_migration(uri)
            self.assertFalse(second["migrated"])
            conn = sqlite3.connect(db_path)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM versi_seleksi WHERE id=9811").fetchone()[0], 1)
            self.assertEqual(conn.execute(
                "SELECT COUNT(*) FROM legacy_unmapped_references WHERE asal_tabel='hasil_seleksi' AND record_id=811 AND nama_kolom='versi_id'"
            ).fetchone()[0], 1)
            conn.close()

    def test_orphan_nullable_references_are_archived_before_nulling(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "orphan_nullable_refs.db")
            uri = f"sqlite:///{db_path}"
            run_sqlite_migration(uri)

            conn = sqlite3.connect(db_path)
            conn.execute("PRAGMA foreign_keys = OFF")
            # Versi seleksi dengan pengaturan_id yang tidak mempunyai parent.
            conn.execute("""
                INSERT INTO versi_seleksi (
                    id, pengaturan_id, versi_ke, dijalankan_oleh,
                    tahun_akademik_snapshot, semester_snapshot, metadata_lengkap,
                    kuota_snapshot, parameter_snapshot_json, bobot_rumus_json
                ) VALUES (701, 9876, 1, 'legacy', '2024/2025', 'Ganjil', 1, 5, '{}', '{}')
            """)
            # Hasil seleksi menyimpan snapshot historis; dua FK-nya sengaja yatim.
            conn.execute("""
                INSERT INTO hasil_seleksi (
                    id, pengaturan_id, versi_id, mahasiswa_id, nim_snapshot, nama_snapshot,
                    fakultas_snapshot, prodi_snapshot, penghasilan_total_snapshot,
                    penghasilan_per_kapita_snapshot, jumlah_tanggungan_snapshot, ipk_snapshot,
                    skor_ipk, skor_prestasi, nilai_ekonomi, kategori_ekonomi, lolos_ekonomi,
                    skor_prioritas, skor_akhir, kategori_prioritas, status_penerimaan
                ) VALUES (
                    702, 9877, 701, 9878, 'NIM-LAMA', 'Nama Lama', 'FT', 'TI',
                    1000000, 250000, 4, 3.5, 87.5, 0, 70, 'Layak', 1,
                    61.25, 67.375, 'Layak', 'Cadangan'
                )
            """)
            conn.commit()
            self.assertTrue(conn.execute("PRAGMA foreign_key_check").fetchall())
            conn.close()

            result = run_sqlite_migration(uri)
            self.assertTrue(result["migrated"])

            conn = sqlite3.connect(db_path)
            conn.execute("PRAGMA foreign_keys = ON")
            self.assertEqual(conn.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(
                conn.execute("SELECT pengaturan_id, metadata_lengkap FROM versi_seleksi WHERE id=701").fetchone(),
                (None, 0),
            )
            self.assertEqual(
                conn.execute("SELECT pengaturan_id, mahasiswa_id FROM hasil_seleksi WHERE id=702").fetchone(),
                (None, None),
            )

            archived = conn.execute("""
                SELECT asal_tabel, record_id, nama_kolom, nilai_referensi_asli, data_record_asli_json
                FROM legacy_unmapped_references
                ORDER BY asal_tabel, record_id, nama_kolom
            """).fetchall()
            self.assertEqual(len(archived), 3)
            archive_map = {(r[0], r[1], r[2]): (r[3], r[4]) for r in archived}
            self.assertEqual(archive_map[("hasil_seleksi", 702, "pengaturan_id")][0], "9877")
            self.assertEqual(archive_map[("hasil_seleksi", 702, "mahasiswa_id")][0], "9878")
            self.assertEqual(archive_map[("versi_seleksi", 701, "pengaturan_id")][0], "9876")
            # Snapshot JSON tetap memuat nilai relasi asli dan informasi hasil seleksi.
            self.assertIn('"pengaturan_id": 9877', archive_map[("hasil_seleksi", 702, "pengaturan_id")][1])
            self.assertIn('"mahasiswa_id": 9878', archive_map[("hasil_seleksi", 702, "mahasiswa_id")][1])
            self.assertIn('"nama_snapshot": "Nama Lama"', archive_map[("hasil_seleksi", 702, "pengaturan_id")][1])
            conn.close()

            # Migrasi ulang tidak menggandakan arsip relasi.
            second = run_sqlite_migration(uri)
            self.assertFalse(second["migrated"])
            conn = sqlite3.connect(db_path)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM legacy_unmapped_references").fetchone()[0], 3)
            conn.close()



if __name__ == "__main__":
    unittest.main()
