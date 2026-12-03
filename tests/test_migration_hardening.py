import importlib.util
import json
import os
import sqlite3
import tempfile
import unittest

MIGRATION_PATH = os.path.join(os.path.dirname(__file__), "..", "models", "migration.py")
spec = importlib.util.spec_from_file_location("migration_hardening", MIGRATION_PATH)
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


class TestMigrationHardening(unittest.TestCase):
    def test_online_backup_includes_committed_wal_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "wal.db")
            source = sqlite3.connect(db_path)
            source.execute("PRAGMA journal_mode=WAL")
            source.execute("CREATE TABLE sample (value INTEGER)")
            source.commit()
            source.execute("INSERT INTO sample VALUES (42)")
            source.commit()

            backup_path = migration.create_verified_backup(db_path)
            backup = sqlite3.connect(backup_path)
            self.assertEqual(backup.execute("SELECT value FROM sample").fetchone(), (42,))
            self.assertEqual(backup.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            backup.close()
            source.close()

    def test_archive_id_conflict_aborts_without_deleting_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "archive.db")
            conn = sqlite3.connect(db_path)
            conn.executescript("""
                CREATE TABLE source_data (id INTEGER PRIMARY KEY, value TEXT);
                CREATE TABLE legacy_unmapped_records (
                    id INTEGER PRIMARY KEY, asal_tabel TEXT NOT NULL, original_id INTEGER,
                    alasan_arsip TEXT NOT NULL, data_asli_json TEXT NOT NULL,
                    migrated_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE (asal_tabel, original_id)
                );
                INSERT INTO source_data VALUES (1, 'new-value');
                INSERT INTO legacy_unmapped_records
                    (asal_tabel, original_id, alasan_arsip, data_asli_json)
                VALUES ('source_data', 1, 'old', '{"id":1,"value":"old-value"}');
            """)
            with self.assertRaises(RuntimeError):
                migration._archive_unmapped_rows(conn, "source_data", "id = 1", "test conflict")
            self.assertEqual(conn.execute("SELECT value FROM source_data WHERE id=1").fetchone(), ("new-value",))
            conn.close()

    def test_reference_archive_conflict_aborts(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = os.path.join(tmp, "reference.db")
            conn = sqlite3.connect(db_path)
            conn.executescript("""
                CREATE TABLE parent (id INTEGER PRIMARY KEY);
                CREATE TABLE child (id INTEGER PRIMARY KEY, parent_id INTEGER);
                CREATE TABLE legacy_unmapped_references (
                    id INTEGER PRIMARY KEY, asal_tabel TEXT NOT NULL, record_id INTEGER,
                    nama_kolom TEXT NOT NULL, nilai_referensi_asli TEXT NOT NULL,
                    alasan_arsip TEXT NOT NULL, data_record_asli_json TEXT NOT NULL,
                    UNIQUE (asal_tabel, record_id, nama_kolom)
                );
                INSERT INTO child VALUES (5, 999);
                INSERT INTO legacy_unmapped_references
                    (asal_tabel, record_id, nama_kolom, nilai_referensi_asli, alasan_arsip, data_record_asli_json)
                VALUES ('child', 5, 'parent_id', '998', 'old', '{"id":5,"parent_id":998}');
            """)
            with self.assertRaises(RuntimeError):
                migration._archive_orphan_reference_values(
                    conn, "child", "parent_id", "parent", "orphan parent"
                )
            self.assertEqual(conn.execute("SELECT parent_id FROM child WHERE id=5").fetchone(), (999,))
            conn.close()


if __name__ == "__main__":
    unittest.main()
