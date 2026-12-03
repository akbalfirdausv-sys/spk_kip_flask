import io
import os
import sqlite3
import sys
from datetime import date

import pytest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app import create_app
from config import TestConfig
from models import db
from models.models import User, Mahasiswa, Prestasi, HasilSeleksi, PengaturanSeleksi, VersiSeleksi, migrate_schema
from routes.auth import is_safe_redirect_url
from services import (
    run_and_save_seleksi,
    create_new_periode,
    update_active_periode,
    resolve_tie_decisions,
)


@pytest.fixture
def client(tmp_path):
    class TmpTestConfig(TestConfig):
        UPLOAD_FOLDER = str(tmp_path / "uploads")

    app = create_app(TmpTestConfig)
    with app.app_context():
        admin = User(username="admin", nama_lengkap="Admin Uji", role="admin")
        admin.set_password("rahasia123")
        db.session.add(admin)
        db.session.commit()
        yield app.test_client()


def login(client, password="rahasia123"):
    return client.post("/login", data={"username": "admin", "password": password}, follow_redirects=True)


def test_security_open_redirect_and_auth(client):
    assert is_safe_redirect_url("/mahasiswa") is True
    assert is_safe_redirect_url("/mahasiswa?q=1#hasil") is True
    assert is_safe_redirect_url("https://evil.example.com") is False
    assert is_safe_redirect_url("//evil.example.com") is False
    assert is_safe_redirect_url("/\\evil.example.com") is False
    assert is_safe_redirect_url("/mahasiswa\r\nLocation: https://evil.example.com") is False

    resp = client.get("/mahasiswa", follow_redirects=False)
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]

    resp_login = client.post("/login?next=https://evil.example.com", data={"username": "admin", "password": "rahasia123"}, follow_redirects=False)
    assert resp_login.status_code == 302
    assert "evil.example.com" not in resp_login.headers["Location"]


def test_upload_magic_bytes_and_private_access(client):
    assert client.get("/prestasi/1/bukti", follow_redirects=False).status_code == 302
    login(client)
    client.post("/mahasiswa/tambah", data={
        "nim": "2401001", "nama": "Siti Aminah", "fakultas": "Teknik",
        "prodi": "Informatika", "jenis_kelas": "Reguler",
        "penghasilan_total": "2000000", "jumlah_tanggungan": "4", "ipk": "3.75",
    }, follow_redirects=True)
    m = Mahasiswa.query.filter_by(nim="2401001").first()

    resp_spoof = client.post("/prestasi/tambah", data={
        "mahasiswa_id": m.id, "bidang": "Lomba Web", "tingkat": "Nasional",
        "peringkat": "Juara 1", "tanggal": date.today().isoformat(),
        "bukti": (io.BytesIO(b"MZ_FAKE_EXE"), "palsu.pdf"),
    }, content_type="multipart/form-data", follow_redirects=True)
    assert resp_spoof.status_code == 400
    assert Prestasi.query.count() == 0

    resp_good = client.post("/prestasi/tambah", data={
        "mahasiswa_id": m.id, "bidang": "Lomba Web", "tingkat": "Nasional",
        "peringkat": "Juara 1", "tanggal": date.today().isoformat(),
        "bukti": (io.BytesIO(b"%PDF-1.4 valid"), "sertifikat.pdf"),
    }, content_type="multipart/form-data", follow_redirects=True)
    assert resp_good.status_code == 200
    assert Prestasi.query.first().bukti_filename != "sertifikat.pdf"


def test_period_identity_snapshot_immutability(client):
    login(client)
    m1 = Mahasiswa(nim="2401001", nama="Budi", fakultas="Teknik", prodi="TI", penghasilan_total=2000000, jumlah_tanggungan=4, ipk=3.60)
    db.session.add(m1)
    db.session.commit()

    # Seleksi pada periode 2026/2027 Ganjil
    p1 = PengaturanSeleksi.query.first()
    update_active_periode(p1, "2026/2027", "Ganjil", 5, "2026-09-01")
    _, sum1 = run_and_save_seleksi(admin_username="admin")
    v1 = db.session.get(VersiSeleksi, sum1["versi_id"])
    assert v1.tahun_akademik_snapshot == "2026/2027"
    assert v1.semester_snapshot == "Ganjil"

    # Ubah periode aktif berhistori secara langsung ditolak
    with pytest.raises(ValueError):
        update_active_periode(p1, "2027/2028", "Genap", 5, "2027-02-01")

    # Buat periode baru 2027/2028 Genap
    create_new_periode("2027/2028", "Genap", 5, "2027-02-01")
    _, sum2 = run_and_save_seleksi(admin_username="admin")
    v2 = db.session.get(VersiSeleksi, sum2["versi_id"])
    assert v2.tahun_akademik_snapshot == "2027/2028"
    assert v2.semester_snapshot == "Genap"

    # Snapshot periode pertama tetap 2026/2027 Ganjil
    db.session.refresh(v1)
    assert v1.tahun_akademik_snapshot == "2026/2027"
    assert v1.semester_snapshot == "Ganjil"
    assert b"2026/2027" in client.get("/riwayat").data


def test_atomic_tie_decision_and_rollback(client):
    login(client)
    p = PengaturanSeleksi.query.first()
    p.kuota = 2
    m1 = Mahasiswa(nim="001", nama="A", fakultas="FT", prodi="TI", penghasilan_total=1600000, jumlah_tanggungan=4, ipk=3.90)
    m2 = Mahasiswa(nim="002", nama="B", fakultas="FT", prodi="TI", penghasilan_total=2000000, jumlah_tanggungan=4, ipk=3.50)
    m3 = Mahasiswa(nim="003", nama="C", fakultas="FT", prodi="TI", penghasilan_total=2000000, jumlah_tanggungan=4, ipk=3.50)
    db.session.add_all([m1, m2, m3])
    db.session.commit()

    _, summary = run_and_save_seleksi(admin_username="admin")
    vid = summary["versi_id"]
    by_nim = {h.nim_snapshot: h for h in HasilSeleksi.query.filter_by(versi_id=vid).all()}

    # 1. Salah satu keputusan tidak valid -> ditolak sebelum mutasi
    with pytest.raises(ValueError):
        resolve_tie_decisions(vid, {by_nim["002"].id: "InvalidStatus", by_nim["003"].id: "Cadangan"}, "Uji", "admin")

    # 2. Jumlah penerima melebihi kuota -> ditolak
    with pytest.raises(ValueError):
        resolve_tie_decisions(vid, {by_nim["002"].id: "Penerima", by_nim["003"].id: "Penerima"}, "Uji", "admin")

    # 3. Kandidat di luar kelompok seri -> ditolak
    with pytest.raises(ValueError):
        resolve_tie_decisions(vid, {by_nim["001"].id: "Cadangan", by_nim["002"].id: "Penerima"}, "Uji", "admin")

    # 4. Exception saat penyimpanan -> rollback memastikan 0 perubahan parsial
    with pytest.raises(RuntimeError):
        resolve_tie_decisions(vid, {by_nim["002"].id: "Penerima", by_nim["003"].id: "Cadangan"}, "Uji rollback", "admin", simulate_error=True)
    db.session.refresh(by_nim["002"])
    db.session.refresh(by_nim["003"])
    assert by_nim["002"].status_penerimaan == "Perlu Keputusan Admin (Seri)"
    assert by_nim["003"].status_penerimaan == "Perlu Keputusan Admin (Seri)"

    # 5. Keputusan duplikat lewat HTTP POST -> ditolak
    resp_dup = client.post("/hasil/putuskan-seri", data={
        "versi_id": vid,
        "catatan_seri": "Uji duplikat",
        f"keputusan_{by_nim['002'].id}": ["Penerima", "Cadangan"],
        f"keputusan_{by_nim['003'].id}": "Cadangan",
    })
    assert resp_dup.status_code == 400

    # 6. Keputusan valid berhasil
    resolve_tie_decisions(vid, {by_nim["002"].id: "Penerima", by_nim["003"].id: "Cadangan"}, "Keputusan rapat tim", "admin")
    db.session.refresh(by_nim["002"])
    assert by_nim["002"].status_sebelum_seri == "Perlu Keputusan Admin (Seri)"
    assert by_nim["002"].status_penerimaan == "Penerima"


def test_legacy_database_migration_and_idempotency(tmp_path):
    legacy_db = tmp_path / "legacy.db"
    conn = sqlite3.connect(str(legacy_db))
    conn.executescript("""
        CREATE TABLE mahasiswa (
            id INTEGER PRIMARY KEY, nim VARCHAR(30) UNIQUE NOT NULL, nama VARCHAR(120) NOT NULL,
            fakultas VARCHAR(100) NOT NULL, prodi VARCHAR(100) NOT NULL, jenis_kelas VARCHAR(50) NOT NULL,
            penghasilan_total FLOAT NOT NULL, jumlah_tanggungan INTEGER NOT NULL, ipk FLOAT NOT NULL
        );
        CREATE TABLE pengaturan_seleksi (
            id INTEGER PRIMARY KEY, tahun_akademik VARCHAR(30) NOT NULL, semester VARCHAR(20) NOT NULL,
            kuota INTEGER NOT NULL, tanggal_seleksi DATE NOT NULL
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
        INSERT INTO mahasiswa VALUES (1, '2020001', 'Mahasiswa Lama', 'FT', 'TI', 'Reguler', 1500000, 4, 3.5);
        INSERT INTO pengaturan_seleksi VALUES (1, '2024/2025', 'Ganjil', 3, '2024-09-01');
        INSERT INTO hasil_seleksi VALUES (1, 1, 1, '2020001', 'Mahasiswa Lama', 'FT', 'TI', 1500000, 375000, 4, 3.5, 87.5, 0, 90.0, 'Sangat Layak', 1, 61.25, 81.38, 'Sangat Layak', 1, 'Penerima');
    """)
    conn.commit()
    conn.close()

    class LegacyConfig(TestConfig):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{legacy_db}"
        UPLOAD_FOLDER = str(tmp_path / "uploads")

    app = create_app(LegacyConfig)
    with app.app_context():
        # Backup tercipta, hasil lama terhubung ke VersiSeleksi 2024/2025 Ganjil
        backups = [f for f in os.listdir(tmp_path) if f.startswith("legacy.db.bak_")]
        assert len(backups) >= 1
        assert Mahasiswa.query.count() == 1
        assert HasilSeleksi.query.count() == 1
        h = HasilSeleksi.query.first()
        assert h.versi_id is not None
        assert h.versi.tahun_akademik_snapshot == "2024/2025"

        # Jalankan migrasi ulang -> tidak duplikasi
        res2 = migrate_schema(db_uri=LegacyConfig.SQLALCHEMY_DATABASE_URI)
        assert res2["migrated_groups"] == 0
        assert VersiSeleksi.query.count() == 1
        assert HasilSeleksi.query.count() == 1
