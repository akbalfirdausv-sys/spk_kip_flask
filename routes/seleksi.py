import json
from flask import Blueprint, render_template, redirect, url_for, flash, request, send_file
from flask_login import login_required, current_user

from algorithms import FUZZY_RULES, validate_mf_params
from models import db
from models.models import Kriteria, PengaturanSeleksi, VersiSeleksi, HasilSeleksi
from routes.main import admin_required
from services import (
    get_active_pengaturan,
    get_latest_versi,
    create_new_periode,
    update_active_periode,
    compute_seleksi_preview,
    run_and_save_seleksi,
    resolve_tie_decisions,
    generate_excel_report,
    generate_pdf_report,
)

seleksi_bp = Blueprint("seleksi", __name__)


@seleksi_bp.route("/kriteria", methods=["GET", "POST"])
@login_required
@admin_required
def kriteria():
    c1 = Kriteria.query.filter_by(kode="C1").first()
    c2 = Kriteria.query.filter_by(kode="C2").first()
    out = Kriteria.query.filter_by(kode="OUTPUT").first()
    pengaturan = get_active_pengaturan()

    if request.method == "POST":
        target = request.form.get("kode")
        try:
            new_params = json.loads(request.form.get("parameter_json", "{}"))
        except json.JSONDecodeError:
            flash("Format JSON parameter tidak valid.", "danger")
            return redirect(url_for("seleksi.kriteria"))

        ok, msg = validate_mf_params(new_params, kode=target, allow_negative=False)
        if not ok:
            flash(f"Validasi parameter gagal: {msg}", "danger")
            return redirect(url_for("seleksi.kriteria"))

        item = Kriteria.query.filter_by(kode=target).first()
        if item:
            item.set_params(new_params)
            if pengaturan and get_latest_versi(pengaturan.id) is not None:
                pengaturan.parameter_berubah = True
            db.session.commit()
            flash(
                f"Parameter {target} diperbarui. Versi hasil seleksi lama tetap utuh; "
                "silakan jalankan proses seleksi ulang untuk membuat versi baru.",
                "success",
            )
        return redirect(url_for("seleksi.kriteria"))

    return render_template("kriteria.html", c1=c1, c2=c2, out=out, rules=FUZZY_RULES, pengaturan=pengaturan)


@seleksi_bp.route("/pengaturan", methods=["GET", "POST"])
@login_required
@admin_required
def pengaturan():
    p = get_active_pengaturan()
    has_history = (VersiSeleksi.query.filter_by(pengaturan_id=p.id).count() > 0) if p else False
    if request.method == "POST":
        mode = request.form.get("mode", "update")
        tahun = request.form.get("tahun_akademik", "")
        sem = request.form.get("semester", "")
        kuota_raw = request.form.get("kuota", "")
        tgl_str = request.form.get("tanggal_seleksi", "")
        try:
            if mode == "periode_baru":
                create_new_periode(tahun, sem, kuota_raw, tgl_str)
                flash("Periode seleksi baru dibuat. Arsip versi periode sebelumnya tetap tersimpan.", "success")
            else:
                update_active_periode(p, tahun, sem, kuota_raw, tgl_str)
                flash("Pengaturan periode seleksi berhasil disimpan.", "success")
        except Exception as err:
            flash(f"Input pengaturan tidak valid: {err}", "danger")
        return redirect(url_for("seleksi.pengaturan"))
    return render_template("pengaturan.html", p=p, has_history=has_history)


@seleksi_bp.route("/seleksi/proses", methods=["GET", "POST"])
@login_required
@admin_required
def proses_seleksi():
    pengaturan = get_active_pengaturan()

    if request.method == "POST" and request.form.get("action") == "simpan":
        konfirmasi_ulang = request.form.get("konfirmasi_ulang") == "1"
        catatan_versi = request.form.get("catatan_versi", "")
        try:
            _, summary = run_and_save_seleksi(
                admin_username=current_user.username,
                konfirmasi_ulang=konfirmasi_ulang,
                catatan_versi=catatan_versi,
            )
            flash(
                f"Hasil seleksi Versi {summary['versi_ke']} berhasil disimpan ({summary['total']} mahasiswa aktif diproses).",
                "success",
            )
            return redirect(url_for("seleksi.hasil_list", versi_id=summary["versi_id"]))
        except Exception as err:
            flash(f"Gagal menyimpan seleksi: {err}", "danger")
            return redirect(url_for("seleksi.proses_seleksi"))

    try:
        ranked, summary = compute_seleksi_preview()
        error_msg = None
    except Exception as err:
        ranked, summary, error_msg = [], None, str(err)

    return render_template(
        "seleksi_proses.html",
        pengaturan=pengaturan,
        ranked=ranked,
        summary=summary,
        error_msg=error_msg,
    )


def _resolve_target_versi(versi_id: int = None, periode_id: int = None):
    if versi_id:
        v = db.session.get(VersiSeleksi, versi_id)
        if v:
            return v, v.pengaturan
    if periode_id:
        p = db.session.get(PengaturanSeleksi, periode_id)
        if p:
            return get_latest_versi(p.id), p
    p = get_active_pengaturan()
    return (get_latest_versi(p.id) if p else None), p


@seleksi_bp.route("/hasil")
@login_required
@admin_required
def hasil_list():
    status = request.args.get("status", "").strip()
    q = request.args.get("q", "").strip()
    versi_id = request.args.get("versi_id", type=int)
    periode_id = request.args.get("periode_id", type=int)

    versi, pengaturan = _resolve_target_versi(versi_id=versi_id, periode_id=periode_id)
    query = HasilSeleksi.query
    if versi:
        query = query.filter_by(versi_id=versi.id)
    else:
        query = query.filter(HasilSeleksi.id == -1)

    if status:
        query = query.filter(HasilSeleksi.status_penerimaan == status)
    if q:
        query = query.filter((HasilSeleksi.nim_snapshot.ilike(f"%{q}%")) | (HasilSeleksi.nama_snapshot.ilike(f"%{q}%")))

    hasil = query.order_by(HasilSeleksi.peringkat.asc().nullslast(), HasilSeleksi.nilai_ekonomi.desc()).all()
    seri_list = [h for h in hasil if h.status_penerimaan == "Perlu Keputusan Admin (Seri)"]
    penerima_tetap = sum(1 for h in HasilSeleksi.query.filter_by(versi_id=versi.id, status_penerimaan="Penerima").all()) if versi else 0
    sisa_kuota = max(0, (versi.kuota_snapshot - penerima_tetap)) if versi else 0

    return render_template(
        "hasil_list.html",
        hasil=hasil,
        seri_list=seri_list,
        sisa_kuota=sisa_kuota,
        status=status,
        q=q,
        pengaturan=pengaturan,
        versi=versi,
    )


@seleksi_bp.route("/hasil/putuskan-seri", methods=["POST"])
@login_required
@admin_required
def putuskan_seri():
    versi_id = request.form.get("versi_id", type=int)
    catatan = request.form.get("catatan_seri", "").strip()
    decisions = {}
    try:
        for key in request.form.keys():
            if key.startswith("keputusan_"):
                vals = request.form.getlist(key)
                if len(vals) > 1:
                    raise ValueError("Terdeteksi keputusan duplikat atau konflik pada kandidat yang sama.")
                hid = int(key.split("_", 1)[1])
                decisions[hid] = vals[0]
        resolve_tie_decisions(versi_id, decisions, catatan, current_user.username)
        flash("Keputusan akhir nilai seri berhasil disimpan beserta catatan audit.", "success")
    except Exception as err:
        flash(f"Gagal menyimpan keputusan seri: {err}", "danger")
        return redirect(url_for("seleksi.hasil_list", versi_id=versi_id)), 400
    return redirect(url_for("seleksi.hasil_list", versi_id=versi_id))


@seleksi_bp.route("/riwayat")
@login_required
@admin_required
def riwayat_seleksi():
    versi_list = VersiSeleksi.query.order_by(VersiSeleksi.waktu_pelaksanaan.desc()).all()
    return render_template("riwayat_seleksi.html", versi_list=versi_list)


@seleksi_bp.route("/hasil/<int:id>/detail")
@login_required
@admin_required
def detail_perhitungan(id):
    h = HasilSeleksi.query.get_or_404(id)
    det = h.detail
    if not det:
        return render_template(
            "detail_perhitungan.html",
            h=h, mu_c1={}, mu_c2={}, aturan_aktif=[], agregasi_sample=[],
            prestasi_dipakai=[], bobot_rumus={}, det=None,
        )
    return render_template(
        "detail_perhitungan.html",
        h=h,
        mu_c1=json.loads(det.mu_c1_json),
        mu_c2=json.loads(det.mu_c2_json),
        aturan_aktif=json.loads(det.aturan_aktif_json),
        agregasi_sample=json.loads(det.agregasi_sample_json),
        prestasi_dipakai=json.loads(det.prestasi_dipakai_json),
        bobot_rumus=json.loads(det.bobot_rumus_json) if det.bobot_rumus_json else {},
        det=det,
    )


@seleksi_bp.route("/laporan")
@login_required
@admin_required
def laporan_print():
    status = request.args.get("status", "").strip()
    versi_id = request.args.get("versi_id", type=int)
    versi, pengaturan = _resolve_target_versi(versi_id=versi_id)
    query = HasilSeleksi.query.filter_by(versi_id=versi.id) if versi else HasilSeleksi.query.filter(HasilSeleksi.id == -1)
    if status:
        query = query.filter(HasilSeleksi.status_penerimaan == status)
    hasil = query.order_by(HasilSeleksi.peringkat.asc().nullslast(), HasilSeleksi.nilai_ekonomi.desc()).all()
    return render_template("laporan_print.html", hasil=hasil, status=status, pengaturan=pengaturan, versi=versi)


def _report_title(versi, status):
    if versi:
        return f"Laporan Seleksi KIP Kuliah - {versi.tahun_akademik_snapshot} ({versi.semester_snapshot}) Versi #{versi.versi_ke} [{status or 'Semua'}]"
    return f"Laporan Seleksi KIP Kuliah ({status or 'Semua'})"


@seleksi_bp.route("/laporan/excel")
@login_required
@admin_required
def laporan_excel():
    status = request.args.get("status", "").strip()
    versi_id = request.args.get("versi_id", type=int)
    versi, _ = _resolve_target_versi(versi_id=versi_id)
    query = HasilSeleksi.query.filter_by(versi_id=versi.id) if versi else HasilSeleksi.query.filter(HasilSeleksi.id == -1)
    if status:
        query = query.filter(HasilSeleksi.status_penerimaan == status)
    hasil = query.order_by(HasilSeleksi.peringkat.asc().nullslast(), HasilSeleksi.nilai_ekonomi.desc()).all()
    buf = generate_excel_report(hasil, judul=_report_title(versi, status))
    return send_file(buf, as_attachment=True, download_name="laporan_seleksi_kip.xlsx", mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@seleksi_bp.route("/laporan/pdf")
@login_required
@admin_required
def laporan_pdf():
    status = request.args.get("status", "").strip()
    versi_id = request.args.get("versi_id", type=int)
    versi, _ = _resolve_target_versi(versi_id=versi_id)
    query = HasilSeleksi.query.filter_by(versi_id=versi.id) if versi else HasilSeleksi.query.filter(HasilSeleksi.id == -1)
    if status:
        query = query.filter(HasilSeleksi.status_penerimaan == status)
    hasil = query.order_by(HasilSeleksi.peringkat.asc().nullslast(), HasilSeleksi.nilai_ekonomi.desc()).all()
    buf = generate_pdf_report(hasil, judul=_report_title(versi, status))
    return send_file(buf, as_attachment=True, download_name="laporan_seleksi_kip.pdf", mimetype="application/pdf")
