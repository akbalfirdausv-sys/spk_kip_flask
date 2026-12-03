"""
Modul Migrasi & Backup Database SQLite yang Aman, Transaksional, dan Idempoten (V9).
- Backup dibuat dan diverifikasi (PRAGMA integrity_check) SEBELUM db.create_all() / DDL.
- Data legacy yang tidak dapat dipetakan (mis. detail_perhitungan tanpa hasil_id atau
  prestasi tanpa mahasiswa_id valid) diarsipkan ke tabel `legacy_unmapped_records`
  dengan mempertahankan ID asli, seluruh kolom/nilai asli, asal tabel, dan waktu migrasi.
- Tidak pernah membuat ID palsu (seperti 0) atau menghapus data sumber sebelum arsip tersimpan.
- Nilai FK yatim pada relasi nullable diarsipkan bersama snapshot baris sebelum FK diubah menjadi NULL.
- Memverifikasi PRAGMA integrity_check & PRAGMA foreign_key_check sebelum COMMIT.
"""

from datetime import datetime, timezone
import json
import logging
import os
import re
import shutil
import sqlite3
from typing import Dict, List, Optional, Set, Tuple
import re

logger = logging.getLogger("spk_kip.migration")

EXPECTED_TABLES_DDL: Dict[str, str] = {
    "users": """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username VARCHAR(80) NOT NULL UNIQUE,
            nama_lengkap VARCHAR(120) NOT NULL,
            password_hash VARCHAR(256) NOT NULL,
            role VARCHAR(30) NOT NULL DEFAULT 'admin',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """,
    "mahasiswa": """
        CREATE TABLE IF NOT EXISTS mahasiswa (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nim VARCHAR(30) NOT NULL UNIQUE,
            nama VARCHAR(120) NOT NULL,
            fakultas VARCHAR(100) NOT NULL,
            prodi VARCHAR(100) NOT NULL,
            jenis_kelas VARCHAR(50) NOT NULL DEFAULT 'Reguler',
            penghasilan_total FLOAT NOT NULL,
            jumlah_tanggungan INTEGER NOT NULL,
            ipk FLOAT NOT NULL,
            is_active BOOLEAN NOT NULL DEFAULT 1,
            nonaktif_pada DATETIME,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """,
    "prestasi": """
        CREATE TABLE IF NOT EXISTS prestasi (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mahasiswa_id INTEGER NOT NULL REFERENCES mahasiswa(id) ON DELETE CASCADE,
            bidang VARCHAR(120) NOT NULL,
            tingkat VARCHAR(50) NOT NULL,
            peringkat VARCHAR(50) NOT NULL,
            tanggal DATE NOT NULL,
            skor INTEGER NOT NULL,
            bukti_filename VARCHAR(255),
            bukti_original_name VARCHAR(255),
            status_verifikasi VARCHAR(30) NOT NULL DEFAULT 'Menunggu',
            alasan_penolakan TEXT,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """,
    "kriteria": """
        CREATE TABLE IF NOT EXISTS kriteria (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kode VARCHAR(20) NOT NULL UNIQUE,
            nama VARCHAR(120) NOT NULL,
            parameter_json TEXT NOT NULL,
            justifikasi TEXT,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """,
    "pengaturan_seleksi": """
        CREATE TABLE IF NOT EXISTS pengaturan_seleksi (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tahun_akademik VARCHAR(30) NOT NULL DEFAULT '2025/2026',
            semester VARCHAR(20) NOT NULL DEFAULT 'Ganjil',
            kuota INTEGER NOT NULL DEFAULT 10,
            tanggal_seleksi DATE NOT NULL,
            aktif BOOLEAN NOT NULL DEFAULT 1,
            parameter_berubah BOOLEAN NOT NULL DEFAULT 0,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (tahun_akademik, semester)
        )
    """,
    "versi_seleksi": """
        CREATE TABLE IF NOT EXISTS versi_seleksi (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pengaturan_id INTEGER REFERENCES pengaturan_seleksi(id) ON DELETE RESTRICT,
            versi_ke INTEGER NOT NULL,
            waktu_pelaksanaan DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            dijalankan_oleh VARCHAR(80) NOT NULL DEFAULT 'admin',
            tahun_akademik_snapshot VARCHAR(40) NOT NULL,
            semester_snapshot VARCHAR(30) NOT NULL,
            metadata_lengkap BOOLEAN NOT NULL DEFAULT 1,
            kuota_snapshot INTEGER NOT NULL,
            tanggal_seleksi_snapshot DATE,
            parameter_snapshot_json TEXT NOT NULL,
            bobot_rumus_json TEXT NOT NULL,
            catatan_versi TEXT,
            UNIQUE (pengaturan_id, versi_ke)
        )
    """,
    "hasil_seleksi": """
        CREATE TABLE IF NOT EXISTS hasil_seleksi (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pengaturan_id INTEGER REFERENCES pengaturan_seleksi(id) ON DELETE RESTRICT,
            versi_id INTEGER NOT NULL REFERENCES versi_seleksi(id) ON DELETE RESTRICT,
            mahasiswa_id INTEGER REFERENCES mahasiswa(id) ON DELETE RESTRICT,
            nim_snapshot VARCHAR(30) NOT NULL,
            nama_snapshot VARCHAR(120) NOT NULL,
            fakultas_snapshot VARCHAR(100) NOT NULL,
            prodi_snapshot VARCHAR(100) NOT NULL,
            penghasilan_total_snapshot FLOAT NOT NULL,
            penghasilan_per_kapita_snapshot FLOAT NOT NULL,
            jumlah_tanggungan_snapshot INTEGER NOT NULL,
            ipk_snapshot FLOAT NOT NULL,
            skor_ipk FLOAT NOT NULL,
            skor_prestasi FLOAT NOT NULL,
            nilai_ekonomi FLOAT NOT NULL,
            kategori_ekonomi VARCHAR(40) NOT NULL,
            lolos_ekonomi BOOLEAN NOT NULL,
            skor_prioritas FLOAT NOT NULL,
            skor_akhir FLOAT NOT NULL,
            kategori_prioritas VARCHAR(40) NOT NULL,
            peringkat INTEGER,
            status_penerimaan VARCHAR(50) NOT NULL,
            status_sebelum_seri VARCHAR(50),
            catatan_seri TEXT,
            diputuskan_oleh VARCHAR(80),
            waktu_keputusan_seri DATETIME,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (versi_id, mahasiswa_id)
        )
    """,
    "detail_perhitungan": """
        CREATE TABLE IF NOT EXISTS detail_perhitungan (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            hasil_id INTEGER NOT NULL UNIQUE REFERENCES hasil_seleksi(id) ON DELETE CASCADE,
            mu_c1_json TEXT NOT NULL,
            mu_c2_json TEXT NOT NULL,
            aturan_aktif_json TEXT NOT NULL,
            agregasi_sample_json TEXT NOT NULL,
            centroid_numerator FLOAT NOT NULL,
            centroid_denominator FLOAT NOT NULL,
            prestasi_dipakai_json TEXT NOT NULL,
            parameter_snapshot_json TEXT NOT NULL,
            bobot_rumus_json TEXT NOT NULL DEFAULT '{}'
        )
    """,
    "legacy_unmapped_records": """
        CREATE TABLE IF NOT EXISTS legacy_unmapped_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            asal_tabel VARCHAR(60) NOT NULL,
            original_id INTEGER,
            alasan_arsip TEXT NOT NULL,
            data_asli_json TEXT NOT NULL,
            migrated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (asal_tabel, original_id)
        )
    """,
    "legacy_unmapped_references": """
        CREATE TABLE IF NOT EXISTS legacy_unmapped_references (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            asal_tabel VARCHAR(60) NOT NULL,
            record_id INTEGER NOT NULL,
            nama_kolom VARCHAR(60) NOT NULL,
            nilai_referensi_asli TEXT NOT NULL,
            alasan_arsip TEXT NOT NULL,
            data_record_asli_json TEXT NOT NULL,
            migrated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            UNIQUE (asal_tabel, record_id, nama_kolom)
        )
    """,
}

EXPECTED_COLUMNS: Dict[str, List[Tuple[str, str]]] = {
    "users": [
        ("username", "VARCHAR(80) NOT NULL DEFAULT ''"),
        ("nama_lengkap", "VARCHAR(120) NOT NULL DEFAULT 'Administrator'"),
        ("password_hash", "VARCHAR(256) NOT NULL DEFAULT ''"),
        ("role", "VARCHAR(30) NOT NULL DEFAULT 'admin'"),
        ("created_at", "DATETIME NOT NULL DEFAULT '1970-01-01 00:00:00'"),
    ],
    "mahasiswa": [
        ("nim", "VARCHAR(30) NOT NULL DEFAULT ''"),
        ("nama", "VARCHAR(120) NOT NULL DEFAULT ''"),
        ("fakultas", "VARCHAR(100) NOT NULL DEFAULT ''"),
        ("prodi", "VARCHAR(100) NOT NULL DEFAULT ''"),
        ("jenis_kelas", "VARCHAR(50) NOT NULL DEFAULT 'Reguler'"),
        ("penghasilan_total", "FLOAT NOT NULL DEFAULT 0.0"),
        ("jumlah_tanggungan", "INTEGER NOT NULL DEFAULT 1"),
        ("ipk", "FLOAT NOT NULL DEFAULT 0.0"),
        ("is_active", "BOOLEAN NOT NULL DEFAULT 1"),
        ("nonaktif_pada", "DATETIME"),
        ("created_at", "DATETIME NOT NULL DEFAULT '1970-01-01 00:00:00'"),
        ("updated_at", "DATETIME NOT NULL DEFAULT '1970-01-01 00:00:00'"),
    ],
    "prestasi": [
        ("mahasiswa_id", "INTEGER"),
        ("bidang", "VARCHAR(120) NOT NULL DEFAULT ''"),
        ("tingkat", "VARCHAR(50) NOT NULL DEFAULT ''"),
        ("peringkat", "VARCHAR(50) NOT NULL DEFAULT ''"),
        ("tanggal", "DATE NOT NULL DEFAULT '1970-01-01'"),
        ("skor", "INTEGER NOT NULL DEFAULT 0"),
        ("bukti_filename", "VARCHAR(255)"),
        ("bukti_original_name", "VARCHAR(255)"),
        ("status_verifikasi", "VARCHAR(30) NOT NULL DEFAULT 'Menunggu'"),
        ("alasan_penolakan", "TEXT"),
        ("created_at", "DATETIME NOT NULL DEFAULT '1970-01-01 00:00:00'"),
    ],
    "kriteria": [
        ("kode", "VARCHAR(20) NOT NULL DEFAULT ''"),
        ("nama", "VARCHAR(120) NOT NULL DEFAULT ''"),
        ("parameter_json", "TEXT NOT NULL DEFAULT '{}'"),
        ("justifikasi", "TEXT"),
        ("updated_at", "DATETIME NOT NULL DEFAULT '1970-01-01 00:00:00'"),
    ],
    "pengaturan_seleksi": [
        ("tahun_akademik", "VARCHAR(30) NOT NULL DEFAULT '2025/2026'"),
        ("semester", "VARCHAR(20) NOT NULL DEFAULT 'Ganjil'"),
        ("kuota", "INTEGER NOT NULL DEFAULT 10"),
        ("tanggal_seleksi", "DATE NOT NULL DEFAULT '1970-01-01'"),
        ("aktif", "BOOLEAN NOT NULL DEFAULT 1"),
        ("parameter_berubah", "BOOLEAN NOT NULL DEFAULT 0"),
        ("created_at", "DATETIME NOT NULL DEFAULT '1970-01-01 00:00:00'"),
        ("updated_at", "DATETIME NOT NULL DEFAULT '1970-01-01 00:00:00'"),
    ],
    "versi_seleksi": [
        ("pengaturan_id", "INTEGER"),
        ("versi_ke", "INTEGER NOT NULL DEFAULT 1"),
        ("waktu_pelaksanaan", "DATETIME NOT NULL DEFAULT '1970-01-01 00:00:00'"),
        ("dijalankan_oleh", "VARCHAR(80) NOT NULL DEFAULT 'admin'"),
        ("tahun_akademik_snapshot", "VARCHAR(40) NOT NULL DEFAULT 'Tidak Tersedia (Data Lama)'"),
        ("semester_snapshot", "VARCHAR(30) NOT NULL DEFAULT 'Tidak Tersedia'"),
        ("metadata_lengkap", "BOOLEAN NOT NULL DEFAULT 1"),
        ("kuota_snapshot", "INTEGER NOT NULL DEFAULT 0"),
        ("tanggal_seleksi_snapshot", "DATE"),
        ("parameter_snapshot_json", "TEXT NOT NULL DEFAULT '{}'"),
        ("bobot_rumus_json", "TEXT NOT NULL DEFAULT '{}'"),
        ("catatan_versi", "TEXT"),
    ],
    "hasil_seleksi": [
        ("pengaturan_id", "INTEGER"),
        ("versi_id", "INTEGER"),
        ("mahasiswa_id", "INTEGER"),
        ("nim_snapshot", "VARCHAR(30) NOT NULL DEFAULT ''"),
        ("nama_snapshot", "VARCHAR(120) NOT NULL DEFAULT ''"),
        ("fakultas_snapshot", "VARCHAR(100) NOT NULL DEFAULT ''"),
        ("prodi_snapshot", "VARCHAR(100) NOT NULL DEFAULT ''"),
        ("penghasilan_total_snapshot", "FLOAT NOT NULL DEFAULT 0.0"),
        ("penghasilan_per_kapita_snapshot", "FLOAT NOT NULL DEFAULT 0.0"),
        ("jumlah_tanggungan_snapshot", "INTEGER NOT NULL DEFAULT 1"),
        ("ipk_snapshot", "FLOAT NOT NULL DEFAULT 0.0"),
        ("skor_ipk", "FLOAT NOT NULL DEFAULT 0.0"),
        ("skor_prestasi", "FLOAT NOT NULL DEFAULT 0.0"),
        ("nilai_ekonomi", "FLOAT NOT NULL DEFAULT 0.0"),
        ("kategori_ekonomi", "VARCHAR(40) NOT NULL DEFAULT 'Tidak Layak'"),
        ("lolos_ekonomi", "BOOLEAN NOT NULL DEFAULT 0"),
        ("skor_prioritas", "FLOAT NOT NULL DEFAULT 0.0"),
        ("skor_akhir", "FLOAT NOT NULL DEFAULT 0.0"),
        ("kategori_prioritas", "VARCHAR(40) NOT NULL DEFAULT 'Dipertimbangkan'"),
        ("peringkat", "INTEGER"),
        ("status_penerimaan", "VARCHAR(50) NOT NULL DEFAULT 'Tidak Terpilih'"),
        ("status_sebelum_seri", "VARCHAR(50)"),
        ("catatan_seri", "TEXT"),
        ("diputuskan_oleh", "VARCHAR(80)"),
        ("waktu_keputusan_seri", "DATETIME"),
        ("created_at", "DATETIME NOT NULL DEFAULT '1970-01-01 00:00:00'"),
    ],
    "detail_perhitungan": [
        ("hasil_id", "INTEGER"),
        ("mu_c1_json", "TEXT NOT NULL DEFAULT '{}'"),
        ("mu_c2_json", "TEXT NOT NULL DEFAULT '{}'"),
        ("aturan_aktif_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("agregasi_sample_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("centroid_numerator", "FLOAT NOT NULL DEFAULT 0.0"),
        ("centroid_denominator", "FLOAT NOT NULL DEFAULT 0.0"),
        ("prestasi_dipakai_json", "TEXT NOT NULL DEFAULT '[]'"),
        ("parameter_snapshot_json", "TEXT NOT NULL DEFAULT '{}'"),
        ("bobot_rumus_json", "TEXT NOT NULL DEFAULT '{}'"),
    ],
    "legacy_unmapped_records": [
        ("asal_tabel", "VARCHAR(60) NOT NULL DEFAULT ''"),
        ("original_id", "INTEGER"),
        ("alasan_arsip", "TEXT NOT NULL DEFAULT ''"),
        ("data_asli_json", "TEXT NOT NULL DEFAULT '{}'"),
        ("migrated_at", "DATETIME NOT NULL DEFAULT '1970-01-01 00:00:00'"),
    ],
    "legacy_unmapped_references": [
        ("asal_tabel", "VARCHAR(60) NOT NULL DEFAULT ''"),
        ("record_id", "INTEGER NOT NULL DEFAULT 0"),
        ("nama_kolom", "VARCHAR(60) NOT NULL DEFAULT ''"),
        ("nilai_referensi_asli", "TEXT NOT NULL DEFAULT ''"),
        ("alasan_arsip", "TEXT NOT NULL DEFAULT ''"),
        ("data_record_asli_json", "TEXT NOT NULL DEFAULT '{}'"),
        ("migrated_at", "DATETIME NOT NULL DEFAULT '1970-01-01 00:00:00'"),
    ],
}

EXPECTED_FOREIGN_KEYS: Dict[str, Set[Tuple[str, str]]] = {
    "prestasi": {("mahasiswa_id", "mahasiswa")},
    "versi_seleksi": {("pengaturan_id", "pengaturan_seleksi")},
    "hasil_seleksi": {
        ("pengaturan_id", "pengaturan_seleksi"),
        ("versi_id", "versi_seleksi"),
        ("mahasiswa_id", "mahasiswa"),
    },
    "detail_perhitungan": {("hasil_id", "hasil_seleksi")},
}

EXPECTED_INDEXES: List[str] = [
    "CREATE INDEX IF NOT EXISTS ix_users_username ON users (username)",
    "CREATE INDEX IF NOT EXISTS ix_mahasiswa_nim ON mahasiswa (nim)",
    "CREATE INDEX IF NOT EXISTS ix_mahasiswa_nama ON mahasiswa (nama)",
    "CREATE INDEX IF NOT EXISTS ix_mahasiswa_is_active ON mahasiswa (is_active)",
    "CREATE INDEX IF NOT EXISTS ix_prestasi_mahasiswa_id ON prestasi (mahasiswa_id)",
    "CREATE INDEX IF NOT EXISTS ix_prestasi_status_verifikasi ON prestasi (status_verifikasi)",
    "CREATE INDEX IF NOT EXISTS ix_kriteria_kode ON kriteria (kode)",
    "CREATE INDEX IF NOT EXISTS ix_pengaturan_seleksi_aktif ON pengaturan_seleksi (aktif)",
    "CREATE INDEX IF NOT EXISTS ix_versi_seleksi_pengaturan_id ON versi_seleksi (pengaturan_id)",
    "CREATE INDEX IF NOT EXISTS ix_hasil_seleksi_pengaturan_id ON hasil_seleksi (pengaturan_id)",
    "CREATE INDEX IF NOT EXISTS ix_hasil_seleksi_versi_id ON hasil_seleksi (versi_id)",
    "CREATE INDEX IF NOT EXISTS ix_hasil_seleksi_mahasiswa_id ON hasil_seleksi (mahasiswa_id)",
    "CREATE INDEX IF NOT EXISTS ix_hasil_seleksi_nim_snapshot ON hasil_seleksi (nim_snapshot)",
    "CREATE INDEX IF NOT EXISTS ix_hasil_seleksi_status_penerimaan ON hasil_seleksi (status_penerimaan)",
    "CREATE INDEX IF NOT EXISTS ix_detail_perhitungan_hasil_id ON detail_perhitungan (hasil_id)",
    "CREATE INDEX IF NOT EXISTS ix_legacy_unmapped_records_asal_tabel ON legacy_unmapped_records (asal_tabel)",
    "CREATE INDEX IF NOT EXISTS ix_legacy_unmapped_references_asal_tabel ON legacy_unmapped_references (asal_tabel)",
]


def extract_sqlite_path(db_uri: Optional[str]) -> Optional[str]:
    if not db_uri or ":memory:" in db_uri or not db_uri.startswith("sqlite:///"):
        return None
    return db_uri.replace("sqlite:///", "", 1)


def _get_table_columns(conn: sqlite3.Connection, table: str) -> set:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {r[1] for r in rows}


def _get_table_column_list(conn: sqlite3.Connection, table: str) -> List[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return [r[1] for r in rows]


def _existing_tables(conn: sqlite3.Connection) -> set:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {r[0] for r in rows}


def _get_table_foreign_keys(conn: sqlite3.Connection, table: str) -> Set[Tuple[str, str]]:
    rows = conn.execute(f"PRAGMA foreign_key_list({table})").fetchall()
    return {(r[3], r[2]) for r in rows}


def _get_expected_index_specs():
    """Membaca nama indeks, tabel, dan kolom dari EXPECTED_INDEXES."""
    specs = []

    for sql in EXPECTED_INDEXES:
        match = re.search(
            r"CREATE\s+INDEX\s+IF\s+NOT\s+EXISTS\s+(\w+)\s+ON\s+(\w+)\s*\(([^)]+)\)",
            sql,
            re.IGNORECASE,
        )
        if not match:
            raise ValueError(f"Definisi indeks tidak valid: {sql}")

        name, table, columns = match.groups()
        specs.append((
            name,
            table,
            [column.strip().strip('"`[]') for column in columns.split(",")],
        ))

    return specs


def _index_is_correct(conn, index_name, table, expected_columns):
    """Memastikan indeks ada, berada pada tabel yang benar, dan kolomnya tepat."""
    rows = conn.execute(f"PRAGMA index_list({table})").fetchall()

    index_row = next(
        (row for row in rows if row[1] == index_name),
        None,
    )

    if index_row is None:
        return False

    # Indeks yang didefinisikan EXPECTED_INDEXES adalah indeks non-unique.
    if index_row[2]:
        return False

    actual_columns = [
        row[2]
        for row in conn.execute(
            f"PRAGMA index_info('{index_name}')"
        ).fetchall()
    ]

    return actual_columns == expected_columns


def _indexes_need_repair(conn):
    """Mendeteksi indeks yang hilang atau definisinya tidak sesuai."""
    for name, table, columns in _get_expected_index_specs():
        if table not in _existing_tables(conn):
            return True

        if not _index_is_correct(conn, name, table, columns):
            return True

    return False


def _ensure_expected_indexes(conn):
    """Membuat indeks yang hilang dan memperbaiki indeks bernama sama yang salah."""
    for name, table, columns in _get_expected_index_specs():
        if _index_is_correct(conn, name, table, columns):
            continue

        conn.execute(f'DROP INDEX IF EXISTS "{name}"')

        conn.execute(
            f'CREATE INDEX "{name}" ON "{table}" '
            f'({", ".join(f""" "{column}" """ for column in columns)})'
        )


def _has_legacy_hasil_unique_constraint(conn: sqlite3.Connection) -> bool:
    idx_rows = conn.execute("PRAGMA index_list(hasil_seleksi)").fetchall()
    for row in idx_rows:
        idx_name = row[1]
        is_unique = row[2]
        if is_unique:
            cols = [c[2] for c in conn.execute(f"PRAGMA index_info('{idx_name}')").fetchall()]
            if cols == ["pengaturan_id", "mahasiswa_id"]:
                return True
    return False


def _table_needs_rebuild(conn: sqlite3.Connection, table: str) -> bool:
    if table in EXPECTED_FOREIGN_KEYS:
        actual_fks = _get_table_foreign_keys(conn, table)
        if not EXPECTED_FOREIGN_KEYS[table].issubset(actual_fks):
            return True
    if table == "hasil_seleksi" and _has_legacy_hasil_unique_constraint(conn):
        return True
    return False


def inspect_migration_needed(conn: sqlite3.Connection) -> bool:
    tables = _existing_tables(conn)
    for tbl in EXPECTED_TABLES_DDL:
        if tbl not in tables:
            return True
    for tbl, col_defs in EXPECTED_COLUMNS.items():
        cols = _get_table_columns(conn, tbl)
        for col_name, _ in col_defs:
            if col_name not in cols:
                return True
    for tbl in EXPECTED_FOREIGN_KEYS:
        if _table_needs_rebuild(conn, tbl):
            return True
    if "hasil_seleksi" in tables:
        cols = _get_table_columns(conn, "hasil_seleksi")
        if "versi_id" in cols:
            orphans = conn.execute("SELECT COUNT(*) FROM hasil_seleksi WHERE versi_id IS NULL").fetchone()[0]
            if orphans > 0:
                return True

    # Skema yang tampak lengkap tetap harus diperiksa: data dapat menjadi orphan
    # akibat import manual, foreign_keys=OFF, atau proses lama yang tidak konsisten.
    # Jika parent table belum tersedia pada database parsial, migrasi tetap berjalan
    # melalui jalur pemeriksaan struktur di atas.
    if EXPECTED_TABLES_DDL.keys() <= tables:
        try:
            if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
                return True
        except sqlite3.DatabaseError:
            # Database parsial/rusak akan diperiksa dan ditangani dalam migrasi;
            # jangan menganggapnya sebagai database yang sudah sinkron.
            return True
    if _indexes_need_repair(conn):
        return True
    return False


def create_verified_backup(db_path: str) -> str:
    if not os.path.exists(db_path) or os.path.getsize(db_path) == 0:
        return ""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    backup_path = f"{db_path}.bak_{stamp}"
    # SQLite Online Backup API menghasilkan snapshot konsisten, termasuk transaksi
    # yang masih berada di WAL/SHM. Menyalin file .db biasa tidak cukup aman.
    source_conn = None
    backup_conn = None
    try:
        source_conn = sqlite3.connect(db_path, timeout=30)
        backup_conn = sqlite3.connect(backup_path, timeout=30)
        source_conn.backup(backup_conn)
        res = backup_conn.execute("PRAGMA integrity_check").fetchone()
        if not res or res[0] != "ok":
            raise RuntimeError(f"Verifikasi integritas backup gagal: {res}")
    except Exception:
        if backup_conn is not None:
            backup_conn.close()
        if source_conn is not None:
            source_conn.close()
        if os.path.exists(backup_path):
            os.remove(backup_path)
        raise
    else:
        backup_conn.close()
        source_conn.close()

    logger.info("Backup database berhasil dibuat dan diverifikasi: %s", backup_path)
    return backup_path


def _archive_unmapped_rows(conn: sqlite3.Connection, table: str, where_sql: str, alasan: str) -> int:
    """
    Memindahkan baris yang tidak dapat dipetakan ke `legacy_unmapped_records`
    dengan mempertahankan ID asli & seluruh kolom/nilai aslinya.
    Baris sumber hanya dihapus setelah baris arsip berhasil disimpan.
    """
    col_names = _get_table_column_list(conn, table)
    col_csv = ", ".join(col_names)
    # rowid diperlukan untuk menghapus tepat satu baris legacy ketika kolom id
    # ada tetapi NULL (misalnya tabel lama tanpa PRIMARY KEY yang benar).
    try:
        rows = conn.execute(
            f"SELECT rowid, {col_csv} FROM {table} WHERE {where_sql}"
        ).fetchall()
        has_rowid = True
    except sqlite3.OperationalError:
        # Tabel WITHOUT ROWID harus memiliki primary key; gunakan ID sebagai fallback.
        rows = conn.execute(f"SELECT {col_csv} FROM {table} WHERE {where_sql}").fetchall()
        has_rowid = False
    if not rows:
        return 0

    archived = 0
    for row in rows:
        source_rowid = row[0] if has_rowid else None
        values = row[1:] if has_rowid else row
        row_dict = dict(zip(col_names, values))
        orig_id = row_dict.get("id")
        payload = json.dumps(row_dict, default=str)

        # UNIQUE(table, original_id) tidak membatasi NULL; setiap baris tanpa ID
        # tetap harus diarsipkan sendiri-sendiri. Transaksi migrasi menjamin
        # arsip dan penghapusan sumber terjadi atomik.
        exists = None
        if orig_id is not None:
            exists = conn.execute(
                "SELECT data_asli_json FROM legacy_unmapped_records WHERE asal_tabel = ? AND original_id = ?",
                (table, orig_id),
            ).fetchone()
        if exists:
            if exists[0] != payload:
                raise RuntimeError(
                    f"Konflik arsip {table} id={orig_id}: isi arsip berbeda dari baris sumber. "
                    "Migrasi dibatalkan untuk mencegah kehilangan data."
                )
        else:
            conn.execute(
                """
                INSERT INTO legacy_unmapped_records (asal_tabel, original_id, alasan_arsip, data_asli_json)
                VALUES (?, ?, ?, ?)
                """,
                (table, orig_id, alasan, payload),
            )

        if has_rowid:
            conn.execute(f"DELETE FROM {table} WHERE rowid = ?", (source_rowid,))
        elif orig_id is not None:
            conn.execute(f"DELETE FROM {table} WHERE id = ?", (orig_id,))
        else:
            raise RuntimeError(
                f"Tidak dapat menghapus baris legacy tanpa rowid dan tanpa id pada tabel {table}; migrasi dibatalkan."
            )
        archived += 1
    return archived


def _rebuild_table_preserving_data(conn: sqlite3.Connection, table: str) -> None:
    old_name = f"{table}__old"
    conn.execute(f"ALTER TABLE {table} RENAME TO {old_name}")
    conn.execute(EXPECTED_TABLES_DDL[table])
    new_cols = _get_table_columns(conn, table)
    old_cols = _get_table_columns(conn, old_name)
    shared = sorted(new_cols & old_cols)
    col_csv = ", ".join(shared)
    conn.execute(f"INSERT INTO {table} ({col_csv}) SELECT {col_csv} FROM {old_name}")
    conn.execute(f"DROP TABLE {old_name}")


def _archive_orphan_reference_values(
    conn: sqlite3.Connection, table: str, column: str, parent_table: str, reason: str
) -> int:
    """Simpan nilai FK yatim beserta snapshot baris sebelum membersihkan relasi aktif.

    Baris utama tetap aktif karena snapshot seleksi tetap bernilai historis; yang
    diarsipkan adalah anomali relasinya, bukan seluruh hasil seleksi.
    """
    columns = _get_table_column_list(conn, table)
    rows = conn.execute(
        f"SELECT {', '.join(columns)} FROM {table} "
        f"WHERE {column} IS NOT NULL AND {column} NOT IN (SELECT id FROM {parent_table})"
    ).fetchall()
    archived = 0
    for row in rows:
        record = dict(zip(columns, row))
        record_id = record.get("id")
        original_value = record.get(column)
        snapshot = json.dumps(record, default=str)
        existing = conn.execute(
            """
            SELECT nilai_referensi_asli, data_record_asli_json
            FROM legacy_unmapped_references
            WHERE asal_tabel = ? AND record_id = ? AND nama_kolom = ?
            """,
            (table, record_id, column),
        ).fetchone()
        if existing:
            if existing != (str(original_value), snapshot):
                raise RuntimeError(
                    f"Konflik arsip referensi {table}.{column} record_id={record_id}; "
                    "migrasi dibatalkan untuk mencegah kehilangan data."
                )
        else:
            conn.execute(
                """
                INSERT INTO legacy_unmapped_references (
                    asal_tabel, record_id, nama_kolom, nilai_referensi_asli,
                    alasan_arsip, data_record_asli_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (table, record_id, column, str(original_value), reason, snapshot),
            )
        archived += 1
    return archived


def _sanitize_orphan_references_and_backfill(conn: sqlite3.Connection) -> Tuple[int, int]:
    """
    Menangani data yatim tanpa membuat ID palsu '0' dan tanpa menghilangkan data historis:
    1. Arsipkan detail_perhitungan yang hasil_id-nya NULL/0/tidak valid ke legacy_unmapped_records.
    2. Arsipkan prestasi yang mahasiswa_id-nya NULL/0/tidak valid ke legacy_unmapped_records.
    3. Putuskan pengaturan_id / mahasiswa_id yatim pada tabel berkolom nullable (hasil_seleksi, versi_seleksi) menjadi NULL.
    4. Backfill hasil_seleksi.versi_id lama ke versi_seleksi.
    """
    archived_count = 0
    archived_count += _archive_unmapped_rows(
        conn,
        "detail_perhitungan",
        "hasil_id IS NULL OR hasil_id = 0 OR hasil_id NOT IN (SELECT id FROM hasil_seleksi)",
        "detail_perhitungan tanpa hasil_id valid di hasil_seleksi",
    )
    archived_count += _archive_unmapped_rows(
        conn,
        "prestasi",
        "mahasiswa_id IS NULL OR mahasiswa_id = 0 OR mahasiswa_id NOT IN (SELECT id FROM mahasiswa)",
        "prestasi tanpa mahasiswa_id valid di mahasiswa",
    )

    # Arsipkan nilai FK yatim + snapshot record sebelum membersihkan kolom FK.
    # INSERT OR IGNORE dan UNIQUE(table, record, column) menjaga idempotensi.
    archived_count += _archive_orphan_reference_values(
        conn, "hasil_seleksi", "pengaturan_id", "pengaturan_seleksi",
        "pengaturan_id menunjuk pengaturan_seleksi yang tidak ditemukan",
    )
    archived_count += _archive_orphan_reference_values(
        conn, "versi_seleksi", "pengaturan_id", "pengaturan_seleksi",
        "pengaturan_id menunjuk pengaturan_seleksi yang tidak ditemukan",
    )
    archived_count += _archive_orphan_reference_values(
        conn, "hasil_seleksi", "mahasiswa_id", "mahasiswa",
        "mahasiswa_id menunjuk mahasiswa yang tidak ditemukan",
    )

    # versi_id wajib NOT NULL. Jika histori lama menunjuk versi yang hilang,
    # simpan nilai relasi asli + snapshot hasil, lalu pulihkan parent placeholder
    # dengan ID yang sama dan metadata_lengkap=0. Ini menjaga histori tetap
    # terhubung tanpa mengarang identitas periode/parameter seleksi.
    archived_count += _archive_orphan_reference_values(
        conn, "hasil_seleksi", "versi_id", "versi_seleksi",
        "versi_id menunjuk versi_seleksi yang tidak ditemukan; parent dipulihkan sebagai metadata tidak lengkap",
    )
    missing_version_ids = conn.execute(
        """
        SELECT DISTINCT versi_id FROM hasil_seleksi
        WHERE versi_id IS NOT NULL
          AND versi_id NOT IN (SELECT id FROM versi_seleksi)
        """
    ).fetchall()
    for (missing_version_id,) in missing_version_ids:
        conn.execute(
            """
            INSERT INTO versi_seleksi (
                id, pengaturan_id, versi_ke, dijalankan_oleh,
                tahun_akademik_snapshot, semester_snapshot, metadata_lengkap,
                kuota_snapshot, tanggal_seleksi_snapshot,
                parameter_snapshot_json, bobot_rumus_json, catatan_versi
            ) VALUES (?, NULL, 1, 'migrasi_sistem', ?, ?, 0, 0, NULL, '{}', '{}', ?)
            """,
            (
                missing_version_id,
                "Tidak Tersedia (Data Lama)",
                "Tidak Tersedia",
                "Versi seleksi lama tidak ditemukan; placeholder dibuat untuk menjaga relasi histori",
            ),
        )

    conn.execute(
        """
        UPDATE hasil_seleksi
        SET pengaturan_id = NULL
        WHERE pengaturan_id IS NOT NULL
          AND pengaturan_id NOT IN (SELECT id FROM pengaturan_seleksi)
        """
    )
    conn.execute(
        """
        UPDATE versi_seleksi
        SET pengaturan_id = NULL, metadata_lengkap = 0
        WHERE pengaturan_id IS NOT NULL
          AND pengaturan_id NOT IN (SELECT id FROM pengaturan_seleksi)
        """
    )
    conn.execute(
        """
        UPDATE hasil_seleksi
        SET mahasiswa_id = NULL
        WHERE mahasiswa_id IS NOT NULL
          AND mahasiswa_id NOT IN (SELECT id FROM mahasiswa)
        """
    )

    migrated_groups = 0
    orphan_groups = conn.execute(
        "SELECT DISTINCT pengaturan_id FROM hasil_seleksi WHERE versi_id IS NULL"
    ).fetchall()
    for (pid,) in orphan_groups:
        p_row = None
        if pid is not None:
            p_row = conn.execute(
                "SELECT tahun_akademik, semester, kuota, tanggal_seleksi FROM pengaturan_seleksi WHERE id = ?",
                (pid,),
            ).fetchone()

        if p_row:
            ta_snap, sem_snap, kuota_snap, tgl_snap = p_row
            meta_ok = 1
            catatan = "Migrasi otomatis dari histori seleksi versi lama"
        else:
            ta_snap = "Tidak Tersedia (Data Lama)"
            sem_snap = "Tidak Tersedia"
            kuota_snap = 0
            tgl_snap = None
            meta_ok = 0
            catatan = "Migrasi otomatis data lama (metadata periode tidak tersedia)"

        if pid is not None:
            existing_v = conn.execute(
                "SELECT id FROM versi_seleksi WHERE pengaturan_id = ? AND versi_ke = 1", (pid,)
            ).fetchone()
        else:
            existing_v = conn.execute(
                "SELECT id FROM versi_seleksi WHERE pengaturan_id IS NULL AND versi_ke = 1"
            ).fetchone()

        if existing_v:
            vid = existing_v[0]
        else:
            cur = conn.execute(
                """
                INSERT INTO versi_seleksi (
                    pengaturan_id, versi_ke, dijalankan_oleh,
                    tahun_akademik_snapshot, semester_snapshot, metadata_lengkap,
                    kuota_snapshot, tanggal_seleksi_snapshot,
                    parameter_snapshot_json, bobot_rumus_json, catatan_versi
                ) VALUES (?, 1, 'migrasi_sistem', ?, ?, ?, ?, ?, '{}', '{}', ?)
                """,
                (pid, ta_snap, sem_snap, meta_ok, kuota_snap, tgl_snap, catatan),
            )
            vid = cur.lastrowid

        if pid is not None:
            conn.execute(
                "UPDATE hasil_seleksi SET versi_id = ? WHERE pengaturan_id = ? AND versi_id IS NULL",
                (vid, pid),
            )
        else:
            conn.execute(
                "UPDATE hasil_seleksi SET versi_id = ? WHERE pengaturan_id IS NULL AND versi_id IS NULL",
                (vid,),
            )
        migrated_groups += 1

    return migrated_groups, archived_count


def run_sqlite_migration(
    db_uri: Optional[str],
    backup_fn=create_verified_backup,
    simulate_migration_error: bool = False,
) -> Dict[str, object]:
    db_path = extract_sqlite_path(db_uri)
    if not db_path:
        return {"backup_created": "", "migrated": False, "migrated_groups": 0, "archived_records": 0}

    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    is_existing_nonempty = os.path.exists(db_path) and os.path.getsize(db_path) > 0

    conn = sqlite3.connect(db_path)
    try:
        existing_tables = _existing_tables(conn)
        needs_migration = inspect_migration_needed(conn)
    finally:
        conn.close()

    if not needs_migration:
        return {"backup_created": "", "migrated": False, "migrated_groups": 0, "archived_records": 0}

    backup_path = ""
    if is_existing_nonempty and len(existing_tables) > 0:
        try:
            backup_path = backup_fn(db_path)
        except Exception as err:
            logger.exception("Backup database gagal sebelum migrasi; migrasi dibatalkan.")
            raise RuntimeError(f"Backup database gagal, migrasi dibatalkan untuk melindungi data asli: {err}") from err

    conn = sqlite3.connect(db_path)
    conn.isolation_level = None
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute("BEGIN IMMEDIATE")

        # 1. Buat tabel yang belum ada (termasuk legacy_unmapped_records)
        for tbl, ddl in EXPECTED_TABLES_DDL.items():
            conn.execute(ddl)

        # 2. Tambah kolom ORM yang hilang pada tabel lama
        for tbl, col_defs in EXPECTED_COLUMNS.items():
            existing_cols = _get_table_columns(conn, tbl)
            for col_name, col_type in col_defs:
                if col_name not in existing_cols:
                    conn.execute(f"ALTER TABLE {tbl} ADD COLUMN {col_name} {col_type}")

        # 3. Arsipkan data legacy tak terpetakan & backfill versi_id
        migrated_groups, archived_count = _sanitize_orphan_references_and_backfill(conn)

        # 4. Rebuild tabel yang kekurangan FK atau masih memakai constraint unik lama
        for tbl in ("prestasi", "versi_seleksi", "hasil_seleksi", "detail_perhitungan"):
            if _table_needs_rebuild(conn, tbl):
                _rebuild_table_preserving_data(conn, tbl)

        # 5. Pastikan seluruh indeks sesuai definisi yang diharapkan
        _ensure_expected_indexes(conn)

        if simulate_migration_error:
            raise RuntimeError("Simulasi kegagalan migrasi untuk pengujian rollback.")

        # 6. Pemeriksaan integritas & foreign key WAJIB lulus SEBELUM COMMIT
        int_res = conn.execute("PRAGMA integrity_check").fetchone()
        if not int_res or int_res[0] != "ok":
            raise RuntimeError(f"Pemeriksaan integritas database gagal: {int_res}")
        fk_violations = conn.execute("PRAGMA foreign_key_check").fetchall()
        if fk_violations:
            raise RuntimeError(f"Pelanggaran integritas foreign key terdeteksi: {fk_violations}")

        conn.execute("COMMIT")
        conn.execute("PRAGMA foreign_keys = ON")

        logger.info(
            "Migrasi selesai tanpa pelanggaran FK. Grup termigrasi: %d, Arsip legacy: %d",
            migrated_groups,
            archived_count,
        )
        return {
            "backup_created": backup_path,
            "migrated": True,
            "migrated_groups": migrated_groups,
            "archived_records": archived_count,
        }
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        logger.exception("Migrasi database gagal dan telah di-rollback. Backup tersedia di: %s", backup_path)
        raise
    finally:
        conn.close()