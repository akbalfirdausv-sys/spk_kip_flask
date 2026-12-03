from datetime import datetime, date
import json
import os
import shutil
from flask_login import UserMixin
from sqlalchemy import text
from werkzeug.security import generate_password_hash, check_password_hash
from . import db


class User(UserMixin, db.Model):
    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False, index=True)
    nama_lengkap = db.Column(db.String(120), nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(30), nullable=False, default="admin")
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)


class Mahasiswa(db.Model):
    __tablename__ = "mahasiswa"

    id = db.Column(db.Integer, primary_key=True)
    nim = db.Column(db.String(30), unique=True, nullable=False, index=True)
    nama = db.Column(db.String(120), nullable=False, index=True)
    fakultas = db.Column(db.String(100), nullable=False)
    prodi = db.Column(db.String(100), nullable=False)
    jenis_kelas = db.Column(db.String(50), nullable=False, default="Reguler")
    penghasilan_total = db.Column(db.Float, nullable=False)
    jumlah_tanggungan = db.Column(db.Integer, nullable=False)
    ipk = db.Column(db.Float, nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True, index=True)
    nonaktif_pada = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    prestasi_list = db.relationship(
        "Prestasi",
        backref="mahasiswa",
        lazy=True,
        cascade="all, delete-orphan",
    )
    hasil_seleksi_list = db.relationship(
        "HasilSeleksi",
        backref="mahasiswa",
        lazy=True,
        passive_deletes=True,
    )

    @property
    def penghasilan_per_kapita(self) -> float:
        if self.jumlah_tanggungan <= 0:
            return 0.0
        return round(self.penghasilan_total / self.jumlah_tanggungan, 2)


class Prestasi(db.Model):
    __tablename__ = "prestasi"

    id = db.Column(db.Integer, primary_key=True)
    mahasiswa_id = db.Column(
        db.Integer,
        db.ForeignKey("mahasiswa.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    bidang = db.Column(db.String(120), nullable=False)
    tingkat = db.Column(db.String(50), nullable=False)
    peringkat = db.Column(db.String(50), nullable=False)
    tanggal = db.Column(db.Date, nullable=False)
    skor = db.Column(db.Integer, nullable=False)
    bukti_filename = db.Column(db.String(255), nullable=True)
    bukti_original_name = db.Column(db.String(255), nullable=True)
    status_verifikasi = db.Column(db.String(30), nullable=False, default="Menunggu", index=True)
    alasan_penolakan = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


class Kriteria(db.Model):
    __tablename__ = "kriteria"

    id = db.Column(db.Integer, primary_key=True)
    kode = db.Column(db.String(20), unique=True, nullable=False, index=True)
    nama = db.Column(db.String(120), nullable=False)
    parameter_json = db.Column(db.Text, nullable=False)
    justifikasi = db.Column(db.Text, nullable=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    def get_params(self) -> dict:
        return json.loads(self.parameter_json)

    def set_params(self, params: dict) -> None:
        self.parameter_json = json.dumps(params)


class PengaturanSeleksi(db.Model):
    __tablename__ = "pengaturan_seleksi"
    __table_args__ = (
        db.UniqueConstraint("tahun_akademik", "semester", name="uq_tahun_semester"),
    )

    id = db.Column(db.Integer, primary_key=True)
    tahun_akademik = db.Column(db.String(30), nullable=False, default="2025/2026")
    semester = db.Column(db.String(20), nullable=False, default="Ganjil")
    kuota = db.Column(db.Integer, nullable=False, default=10)
    tanggal_seleksi = db.Column(db.Date, nullable=False, default=date.today)
    aktif = db.Column(db.Boolean, nullable=False, default=True, index=True)
    parameter_berubah = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    versi_list = db.relationship("VersiSeleksi", backref="pengaturan", lazy=True, order_by="VersiSeleksi.versi_ke.desc()")
    hasil_list = db.relationship("HasilSeleksi", backref="pengaturan", lazy=True)


class VersiSeleksi(db.Model):
    __tablename__ = "versi_seleksi"
    __table_args__ = (
        db.UniqueConstraint("pengaturan_id", "versi_ke", name="uq_pengaturan_versi"),
    )

    id = db.Column(db.Integer, primary_key=True)
    pengaturan_id = db.Column(
        db.Integer,
        db.ForeignKey("pengaturan_seleksi.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    versi_ke = db.Column(db.Integer, nullable=False)
    waktu_pelaksanaan = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    dijalankan_oleh = db.Column(db.String(80), nullable=False, default="admin")
    # Snapshot identitas periode seleksi (tidak ikut berubah jika periode aktif diubah)
    tahun_akademik_snapshot = db.Column(db.String(40), nullable=False)
    semester_snapshot = db.Column(db.String(30), nullable=False)
    metadata_lengkap = db.Column(db.Boolean, nullable=False, default=True)
    kuota_snapshot = db.Column(db.Integer, nullable=False)
    tanggal_seleksi_snapshot = db.Column(db.Date, nullable=True)
    parameter_snapshot_json = db.Column(db.Text, nullable=False)
    bobot_rumus_json = db.Column(db.Text, nullable=False)
    catatan_versi = db.Column(db.Text, nullable=True)

    hasil_list = db.relationship("HasilSeleksi", backref="versi", lazy=True)


class HasilSeleksi(db.Model):
    __tablename__ = "hasil_seleksi"
    __table_args__ = (
        db.UniqueConstraint("versi_id", "mahasiswa_id", name="uq_versi_mahasiswa"),
    )

    id = db.Column(db.Integer, primary_key=True)
    pengaturan_id = db.Column(
        db.Integer,
        db.ForeignKey("pengaturan_seleksi.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    versi_id = db.Column(
        db.Integer,
        db.ForeignKey("versi_seleksi.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    mahasiswa_id = db.Column(
        db.Integer,
        db.ForeignKey("mahasiswa.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    nim_snapshot = db.Column(db.String(30), nullable=False, index=True)
    nama_snapshot = db.Column(db.String(120), nullable=False)
    fakultas_snapshot = db.Column(db.String(100), nullable=False)
    prodi_snapshot = db.Column(db.String(100), nullable=False)
    penghasilan_total_snapshot = db.Column(db.Float, nullable=False)
    penghasilan_per_kapita_snapshot = db.Column(db.Float, nullable=False)
    jumlah_tanggungan_snapshot = db.Column(db.Integer, nullable=False)
    ipk_snapshot = db.Column(db.Float, nullable=False)

    skor_ipk = db.Column(db.Float, nullable=False)
    skor_prestasi = db.Column(db.Float, nullable=False)
    nilai_ekonomi = db.Column(db.Float, nullable=False)
    kategori_ekonomi = db.Column(db.String(40), nullable=False)
    lolos_ekonomi = db.Column(db.Boolean, nullable=False)
    skor_prioritas = db.Column(db.Float, nullable=False)
    skor_akhir = db.Column(db.Float, nullable=False)
    kategori_prioritas = db.Column(db.String(40), nullable=False)
    peringkat = db.Column(db.Integer, nullable=True)
    status_penerimaan = db.Column(db.String(50), nullable=False, index=True)

    status_sebelum_seri = db.Column(db.String(50), nullable=True)
    catatan_seri = db.Column(db.Text, nullable=True)
    diputuskan_oleh = db.Column(db.String(80), nullable=True)
    waktu_keputusan_seri = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)

    detail = db.relationship(
        "DetailPerhitungan",
        backref="hasil_seleksi",
        uselist=False,
        cascade="all, delete-orphan",
    )


class DetailPerhitungan(db.Model):
    __tablename__ = "detail_perhitungan"

    id = db.Column(db.Integer, primary_key=True)
    hasil_id = db.Column(
        db.Integer,
        db.ForeignKey("hasil_seleksi.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    mu_c1_json = db.Column(db.Text, nullable=False)
    mu_c2_json = db.Column(db.Text, nullable=False)
    aturan_aktif_json = db.Column(db.Text, nullable=False)
    agregasi_sample_json = db.Column(db.Text, nullable=False)
    centroid_numerator = db.Column(db.Float, nullable=False)
    centroid_denominator = db.Column(db.Float, nullable=False)
    prestasi_dipakai_json = db.Column(db.Text, nullable=False)
    parameter_snapshot_json = db.Column(db.Text, nullable=False)
    bobot_rumus_json = db.Column(db.Text, nullable=False)


class LegacyUnmappedRecord(db.Model):
    __tablename__ = "legacy_unmapped_records"
    __table_args__ = (
        db.UniqueConstraint("asal_tabel", "original_id", name="uq_legacy_asal_original"),
    )

    id = db.Column(db.Integer, primary_key=True)
    asal_tabel = db.Column(db.String(60), nullable=False, index=True)
    original_id = db.Column(db.Integer, nullable=True)
    alasan_arsip = db.Column(db.Text, nullable=False)
    data_asli_json = db.Column(db.Text, nullable=False)
    migrated_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)


def backup_sqlite_if_exists(db_uri: str) -> str:
    from .migration import create_verified_backup, extract_sqlite_path
    p = extract_sqlite_path(db_uri)
    return create_verified_backup(p) if p else ""


def migrate_schema(db_uri: str = None) -> dict:
    from .migration import run_sqlite_migration
    return run_sqlite_migration(db_uri=db_uri)
