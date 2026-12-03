import os
import uuid
import logging
from datetime import date, datetime
from functools import wraps
from flask import (
    Blueprint, render_template, redirect, url_for, flash, request,
    current_app, send_from_directory, abort
)
from flask_login import login_required, current_user
from flask_wtf import FlaskForm
from flask_wtf.file import FileField, FileAllowed
from wtforms import StringField, FloatField, IntegerField, SelectField, DateField, SubmitField
from wtforms.validators import DataRequired, NumberRange, Length
from werkzeug.utils import secure_filename

from algorithms import get_prestasi_score
from models import db
from models.models import Mahasiswa, Prestasi, HasilSeleksi
from services import get_active_pengaturan, get_latest_versi

main_bp = Blueprint("main", __name__)
logger = logging.getLogger("spk_kip.uploads")


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not current_user.is_authenticated or current_user.role != "admin":
            abort(403)
        return f(*args, **kwargs)
    return decorated


class MahasiswaForm(FlaskForm):
    nim = StringField("NIM", validators=[DataRequired(), Length(min=4, max=30)])
    nama = StringField("Nama Lengkap", validators=[DataRequired(), Length(max=120)])
    fakultas = StringField("Fakultas", validators=[DataRequired(), Length(max=100)])
    prodi = StringField("Program Studi", validators=[DataRequired(), Length(max=100)])
    jenis_kelas = SelectField("Jenis Kelas", choices=[("Reguler", "Reguler"), ("Karyawan", "Karyawan")])
    penghasilan_total = FloatField(
        "Penghasilan Total Orang Tua per Bulan (Rp)",
        validators=[DataRequired(), NumberRange(min=0, message="Penghasilan tidak boleh negatif.")],
    )
    jumlah_tanggungan = IntegerField(
        "Jumlah Anggota Keluarga yang Dibiayai (Termasuk Mahasiswa)",
        validators=[DataRequired(), NumberRange(min=1, message="Minimal 1 orang (termasuk pendaftar).")],
    )
    ipk = FloatField("IPK (0.00 - 4.00)", validators=[DataRequired(), NumberRange(min=0.0, max=4.0)])
    submit = SubmitField("Simpan Data")


class PrestasiForm(FlaskForm):
    mahasiswa_id = SelectField("Mahasiswa", coerce=int, validators=[DataRequired()])
    bidang = StringField("Bidang / Nama Kompetisi", validators=[DataRequired(), Length(max=120)])
    tingkat = SelectField(
        "Tingkat",
        choices=[("Kabupaten/Kota", "Kabupaten/Kota"), ("Provinsi", "Provinsi"), ("Nasional", "Nasional"), ("Internasional", "Internasional")],
    )
    peringkat = SelectField(
        "Peringkat",
        choices=[("Peserta", "Peserta"), ("Finalis", "Finalis"), ("Juara 3", "Juara 3"), ("Juara 2", "Juara 2"), ("Juara 1", "Juara 1")],
    )
    tanggal = DateField("Tanggal Prestasi", validators=[DataRequired()], default=date.today)
    bukti = FileField("Bukti Prestasi (PDF/JPG/PNG, maks 5 MB)", validators=[FileAllowed(["pdf", "png", "jpg", "jpeg"], "Format berkas tidak diizinkan.")])
    submit = SubmitField("Simpan Prestasi")


def _validate_file_signature(stream, ext: str) -> bool:
    pos = stream.tell()
    header = stream.read(16)
    stream.seek(pos)
    if ext == "pdf":
        return header.startswith(b"%PDF-")
    if ext == "png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if ext in ("jpg", "jpeg"):
        return header.startswith(b"\xff\xd8\xff")
    return False


def _save_private_upload(file_storage):
    if not file_storage or not file_storage.filename:
        return None, None
    orig = secure_filename(file_storage.filename)
    ext = orig.rsplit(".", 1)[-1].lower() if "." in orig else ""
    if ext not in current_app.config["ALLOWED_EXTENSIONS"]:
        raise ValueError("Ekstensi berkas tidak diizinkan (hanya PDF, PNG, JPG, JPEG).")
    mime = (file_storage.mimetype or "").lower()
    if mime and mime not in current_app.config["ALLOWED_MIMES"]:
        raise ValueError("Tipe MIME berkas tidak diizinkan.")
    if not _validate_file_signature(file_storage.stream, ext):
        raise ValueError("Isi berkas tidak sesuai dengan signature format PDF/PNG/JPG yang valid.")
    random_name = f"{uuid.uuid4().hex}.{ext}"
    os.makedirs(current_app.config["UPLOAD_FOLDER"], exist_ok=True)
    destination = os.path.join(current_app.config["UPLOAD_FOLDER"], random_name)
    try:
        file_storage.save(destination)
    except Exception:
        try:
            if os.path.exists(destination):
                os.remove(destination)
        except OSError:
            logger.exception("Gagal membersihkan file upload parsial: %s", destination)
        raise
    return random_name, orig


@main_bp.route("/")
@login_required
@admin_required
def dashboard():
    total_mhs = Mahasiswa.query.filter_by(is_active=True).count()
    total_prestasi = Prestasi.query.count()
    prestasi_menunggu = Prestasi.query.filter_by(status_verifikasi="Menunggu").count()

    pengaturan = get_active_pengaturan()
    latest_v = get_latest_versi(pengaturan.id) if pengaturan else None
    hasil_all = HasilSeleksi.query.filter_by(versi_id=latest_v.id).all() if latest_v else []
    lolos_ekonomi = sum(1 for h in hasil_all if h.lolos_ekonomi)
    penerima = sum(1 for h in hasil_all if h.status_penerimaan == "Penerima")
    cadangan = sum(1 for h in hasil_all if h.status_penerimaan == "Cadangan")
    tidak_layak = sum(1 for h in hasil_all if h.status_penerimaan == "Tidak Terpilih")

    return render_template(
        "dashboard.html",
        total_mhs=total_mhs,
        total_prestasi=total_prestasi,
        prestasi_menunggu=prestasi_menunggu,
        lolos_ekonomi=lolos_ekonomi,
        penerima=penerima,
        cadangan=cadangan,
        tidak_layak=tidak_layak,
        pengaturan=pengaturan,
        latest_v=latest_v,
    )


@main_bp.route("/mahasiswa")
@login_required
@admin_required
def mahasiswa_list():
    q = request.args.get("q", "").strip()
    fakultas = request.args.get("fakultas", "").strip()
    status_aktif = request.args.get("status_aktif", "aktif").strip()
    page = request.args.get("page", 1, type=int)

    query = Mahasiswa.query
    if status_aktif == "aktif":
        query = query.filter(Mahasiswa.is_active.is_(True))
    elif status_aktif == "nonaktif":
        query = query.filter(Mahasiswa.is_active.is_(False))

    if q:
        query = query.filter((Mahasiswa.nim.ilike(f"%{q}%")) | (Mahasiswa.nama.ilike(f"%{q}%")))
    if fakultas:
        query = query.filter(Mahasiswa.fakultas == fakultas)

    pagination = query.order_by(Mahasiswa.nim.asc()).paginate(page=page, per_page=10, error_out=False)
    fakultas_list = [r[0] for r in db.session.query(Mahasiswa.fakultas).distinct().all()]
    archived_ids = {
        r[0] for r in db.session.query(HasilSeleksi.mahasiswa_id).filter(HasilSeleksi.mahasiswa_id.isnot(None)).distinct().all()
    }
    return render_template(
        "mahasiswa_list.html",
        pagination=pagination,
        q=q,
        fakultas=fakultas,
        status_aktif=status_aktif,
        fakultas_list=fakultas_list,
        archived_ids=archived_ids,
    )


@main_bp.route("/mahasiswa/tambah", methods=["GET", "POST"])
@login_required
@admin_required
def mahasiswa_create():
    form = MahasiswaForm()
    if form.validate_on_submit():
        if Mahasiswa.query.filter_by(nim=form.nim.data.strip()).first():
            flash("NIM sudah terdaftar.", "danger")
            return render_template("mahasiswa_form.html", form=form, title="Tambah Mahasiswa")
        m = Mahasiswa(
            nim=form.nim.data.strip(),
            nama=form.nama.data.strip(),
            fakultas=form.fakultas.data.strip(),
            prodi=form.prodi.data.strip(),
            jenis_kelas=form.jenis_kelas.data,
            penghasilan_total=form.penghasilan_total.data,
            jumlah_tanggungan=form.jumlah_tanggungan.data,
            ipk=form.ipk.data,
            is_active=True,
        )
        db.session.add(m)
        db.session.commit()
        flash("Data mahasiswa berhasil ditambahkan.", "success")
        return redirect(url_for("main.mahasiswa_list"))
    return render_template("mahasiswa_form.html", form=form, title="Tambah Mahasiswa")


@main_bp.route("/mahasiswa/<int:id>")
@login_required
@admin_required
def mahasiswa_detail(id):
    m = Mahasiswa.query.get_or_404(id)
    return render_template("mahasiswa_detail.html", m=m)


@main_bp.route("/mahasiswa/<int:id>/edit", methods=["GET", "POST"])
@login_required
@admin_required
def mahasiswa_edit(id):
    m = Mahasiswa.query.get_or_404(id)
    form = MahasiswaForm(obj=m)
    if form.validate_on_submit():
        dup = Mahasiswa.query.filter(Mahasiswa.nim == form.nim.data.strip(), Mahasiswa.id != m.id).first()
        if dup:
            flash("NIM sudah digunakan mahasiswa lain.", "danger")
            return render_template("mahasiswa_form.html", form=form, title="Edit Mahasiswa")
        form.populate_obj(m)
        db.session.commit()
        flash("Data mahasiswa berhasil diperbarui.", "success")
        return redirect(url_for("main.mahasiswa_list"))
    return render_template("mahasiswa_form.html", form=form, title="Edit Mahasiswa")


@main_bp.route("/mahasiswa/<int:id>/hapus", methods=["POST"])
@login_required
@admin_required
def mahasiswa_delete(id):
    m = Mahasiswa.query.get_or_404(id)
    has_history = HasilSeleksi.query.filter_by(mahasiswa_id=m.id).count() > 0
    if has_history:
        # Soft delete: pertahankan data mahasiswa, prestasi, dan bukti untuk audit historis
        m.is_active = False
        m.nonaktif_pada = datetime.utcnow()
        db.session.commit()
        flash(
            f"Mahasiswa {m.nim} memiliki arsip seleksi sehingga dinonaktifkan (soft delete). "
            "Riwayat seleksi, prestasi, dan bukti audit tetap dipertahankan.",
            "warning",
        )
    else:
        db.session.delete(m)
        db.session.commit()
        flash("Data mahasiswa belum pernah mengikuti seleksi dan berhasil dihapus permanen.", "info")
    return redirect(url_for("main.mahasiswa_list"))


@main_bp.route("/mahasiswa/<int:id>/aktifkan", methods=["POST"])
@login_required
@admin_required
def mahasiswa_restore(id):
    m = Mahasiswa.query.get_or_404(id)
    m.is_active = True
    m.nonaktif_pada = None
    db.session.commit()
    flash(f"Mahasiswa {m.nim} diaktifkan kembali.", "success")
    return redirect(url_for("main.mahasiswa_list"))


@main_bp.route("/prestasi")
@login_required
@admin_required
def prestasi_list():
    status = request.args.get("status", "").strip()
    query = Prestasi.query.join(Mahasiswa)
    if status:
        query = query.filter(Prestasi.status_verifikasi == status)
    items = query.order_by(Prestasi.created_at.desc()).all()
    return render_template("prestasi_list.html", items=items, status=status)


@main_bp.route("/prestasi/tambah", methods=["GET", "POST"])
@login_required
@admin_required
def prestasi_create():
    form = PrestasiForm()
    form.mahasiswa_id.choices = [
        (m.id, f"{m.nim} - {m.nama}")
        for m in Mahasiswa.query.filter_by(is_active=True).order_by(Mahasiswa.nim.asc()).all()
    ]
    if form.validate_on_submit():
        try:
            saved_name, orig_name = _save_private_upload(form.bukti.data)
        except ValueError as err:
            flash(str(err), "danger")
            return render_template("prestasi_form.html", form=form, title="Tambah Prestasi"), 400
        skor = get_prestasi_score(form.tingkat.data, form.peringkat.data)
        p = Prestasi(
            mahasiswa_id=form.mahasiswa_id.data,
            bidang=form.bidang.data.strip(),
            tingkat=form.tingkat.data,
            peringkat=form.peringkat.data,
            tanggal=form.tanggal.data,
            skor=skor,
            bukti_filename=saved_name,
            bukti_original_name=orig_name,
            status_verifikasi="Menunggu",
        )
        db.session.add(p)
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            if saved_name:
                try:
                    os.remove(os.path.join(current_app.config["UPLOAD_FOLDER"], saved_name))
                except FileNotFoundError:
                    pass
                except OSError:
                    logger.exception("Gagal membersihkan bukti prestasi setelah transaksi database gagal.")
            raise
        flash("Data prestasi berhasil ditambahkan dan menunggu verifikasi.", "success")
        return redirect(url_for("main.prestasi_list"))
    return render_template("prestasi_form.html", form=form, title="Tambah Prestasi")


@main_bp.route("/prestasi/<int:id>/verifikasi", methods=["POST"])
@login_required
@admin_required
def prestasi_verify(id):
    p = Prestasi.query.get_or_404(id)
    p.status_verifikasi = "Terverifikasi"
    p.alasan_penolakan = None
    db.session.commit()
    flash("Prestasi berhasil diverifikasi.", "success")
    return redirect(url_for("main.prestasi_list"))


@main_bp.route("/prestasi/<int:id>/tolak", methods=["POST"])
@login_required
@admin_required
def prestasi_reject(id):
    p = Prestasi.query.get_or_404(id)
    alasan = request.form.get("alasan_penolakan", "").strip()
    if not alasan:
        flash("Alasan penolakan wajib diisi.", "danger")
        return redirect(url_for("main.prestasi_list"))
    p.status_verifikasi = "Ditolak"
    p.alasan_penolakan = alasan
    db.session.commit()
    flash("Prestasi ditolak beserta alasannya.", "warning")
    return redirect(url_for("main.prestasi_list"))


@main_bp.route("/prestasi/<int:id>/hapus", methods=["POST"])
@login_required
@admin_required
def prestasi_delete(id):
    p = Prestasi.query.get_or_404(id)
    # Lindungi bukti prestasi jika mahasiswa sudah memiliki arsip seleksi
    has_archive = HasilSeleksi.query.filter_by(mahasiswa_id=p.mahasiswa_id).count() > 0
    if has_archive and p.status_verifikasi == "Terverifikasi":
        flash("Prestasi terverifikasi milik mahasiswa yang sudah memiliki arsip seleksi tidak dapat dihapus demi integritas audit.", "danger")
        return redirect(url_for("main.prestasi_list"))
    filename_to_delete = p.bukti_filename
    db.session.delete(p)
    db.session.commit()
    # Hapus file setelah transaksi DB berhasil agar kegagalan commit tidak
    # meninggalkan record prestasi tanpa bukti. Nama file harus basename.
    if filename_to_delete and os.path.basename(filename_to_delete) == filename_to_delete:
        path = os.path.join(current_app.config["UPLOAD_FOLDER"], filename_to_delete)
        try:
            if os.path.isfile(path):
                os.remove(path)
        except OSError:
            logger.exception("Record prestasi terhapus, tetapi file bukti gagal dibersihkan: %s", path)
    flash("Data prestasi dihapus.", "info")
    return redirect(url_for("main.prestasi_list"))


@main_bp.route("/prestasi/<int:id>/bukti")
@login_required
@admin_required
def prestasi_bukti(id):
    p = Prestasi.query.get_or_404(id)
    if not p.bukti_filename:
        abort(404)
    return send_from_directory(current_app.config["UPLOAD_FOLDER"], p.bukti_filename)
