"""
Layanan Proses Seleksi Dua Tahap, Versi Riwayat dengan Snapshot Periode,
Validasi Periode Ketat, & Transaksi Atomik Keputusan Nilai Seri.
"""

import json
import re
import math
from datetime import date, datetime
from typing import Dict, Any, Tuple, List, Optional

from algorithms import (
    DEFAULT_C1_PARAMS,
    DEFAULT_C2_PARAMS,
    DEFAULT_OUTPUT_PARAMS,
    evaluate_mamdani,
    compute_student_prestasi_score,
    normalize_ipk,
    compute_priority_score,
    compute_final_score,
    classify_priority,
    rank_and_apply_quota,
)
from models import db
from models.models import (
    Mahasiswa,
    Kriteria,
    PengaturanSeleksi,
    VersiSeleksi,
    HasilSeleksi,
    DetailPerhitungan,
)


BOBOT_RUMUS_SNAPSHOT = {
    "tahap_1": "Fuzzy Mamdani (C1: Penghasilan per Kapita, C2: Jumlah Tanggungan, AND=MIN, Implikasi=MIN, Agregasi=MAX, Defuzzifikasi=Centroid 1001 titik)",
    "ambang_ekonomi": "E >= 60",
    "normalisasi_ipk": "S_IPK = (IPK / 4.00) * 100",
    "skor_prioritas": "S_P = (0.7 * S_IPK) + (0.3 * S_Prestasi)",
    "skor_akhir": "S_Akhir = (0.7 * E) + (0.3 * S_P)",
}


def get_active_pengaturan() -> Optional[PengaturanSeleksi]:
    return PengaturanSeleksi.query.filter_by(aktif=True).order_by(PengaturanSeleksi.id.desc()).first()


def get_latest_versi(pengaturan_id: int) -> Optional[VersiSeleksi]:
    return VersiSeleksi.query.filter_by(pengaturan_id=pengaturan_id).order_by(VersiSeleksi.versi_ke.desc()).first()


def ensure_default_kriteria_and_pengaturan() -> None:
    if not Kriteria.query.filter_by(kode="C1").first():
        db.session.add(Kriteria(
            kode="C1",
            nama="Penghasilan per Kapita (Rp/bulan)",
            parameter_json=json.dumps(DEFAULT_C1_PARAMS),
            justifikasi=(
                "Asumsi desain penelitian untuk penghasilan per kapita rumah tangga rentan ekonomi "
                "(Rendah <= Rp 1 jt, Sedang Rp 750 rb - Rp 2,25 jt, Tinggi >= Rp 1,75 jt). "
                "Bukan hasil survei empiris lapangan dan dapat dikonfigurasi admin."
            ),
        ))
    if not Kriteria.query.filter_by(kode="C2").first():
        db.session.add(Kriteria(
            kode="C2",
            nama="Jumlah Tanggungan Keluarga",
            parameter_json=json.dumps(DEFAULT_C2_PARAMS),
            justifikasi=(
                "Asumsi desain untuk jumlah anggota keluarga yang dibiayai orang tua termasuk pendaftar "
                "(Sedikit 1-3 orang, Sedang 2-6 orang, Banyak >= 5 orang)."
            ),
        ))
    if not Kriteria.query.filter_by(kode="OUTPUT").first():
        db.session.add(Kriteria(
            kode="OUTPUT",
            nama="Kelayakan Ekonomi (Universe 0-100)",
            parameter_json=json.dumps(DEFAULT_OUTPUT_PARAMS),
            justifikasi=(
                "Empat himpunan output saling beririsan pada rentang 0-100 sehingga seluruh domain "
                "tercakup dan defuzzifikasi centroid selalu terdefinisi."
            ),
        ))
    if not PengaturanSeleksi.query.first():
        db.session.add(PengaturanSeleksi(
            tahun_akademik="2025/2026",
            semester="Ganjil",
            kuota=5,
            tanggal_seleksi=date.today(),
            aktif=True,
            parameter_berubah=False,
        ))
    db.session.commit()


def validate_periode_input(
    tahun_akademik: str,
    semester: str,
    kuota_raw: Any,
    tanggal_str: str,
    exclude_id: Optional[int] = None,
) -> Tuple[str, str, int, date]:
    ta = (tahun_akademik or "").strip()
    if not re.match(r"^\d{4}/\d{4}$", ta):
        raise ValueError("Format Tahun Akademik harus YYYY/YYYY (contoh: 2025/2026).")
    y1, y2 = int(ta[:4]), int(ta[5:])
    if y2 != y1 + 1:
        raise ValueError("Tahun kedua pada Tahun Akademik harus tepat satu tahun setelah tahun pertama (contoh: 2025/2026).")

    sem = (semester or "").strip()
    if sem not in {"Ganjil", "Genap"}:
        raise ValueError("Semester harus bernilai 'Ganjil' atau 'Genap'.")

    try:
        kuota = int(kuota_raw)
    except (TypeError, ValueError):
        raise ValueError("Kuota penerima harus berupa bilangan bulat.")
    if kuota <= 0:
        raise ValueError("Kuota penerima harus bilangan bulat positif (minimal 1).")

    if not tanggal_str or not str(tanggal_str).strip():
        raise ValueError("Tanggal seleksi wajib diisi.")
    try:
        tgl = date.fromisoformat(str(tanggal_str).strip())
    except ValueError:
        raise ValueError("Format tanggal seleksi harus YYYY-MM-DD.")

    dup_query = PengaturanSeleksi.query.filter_by(tahun_akademik=ta, semester=sem)
    if exclude_id is not None:
        dup_query = dup_query.filter(PengaturanSeleksi.id != exclude_id)
    if dup_query.first():
        raise ValueError(f"Periode {ta} Semester {sem} sudah terdaftar. Gunakan periode lain atau buat periode baru.")

    return ta, sem, kuota, tgl


def create_new_periode(tahun_akademik: str, semester: str, kuota_raw: Any, tanggal_str: str) -> PengaturanSeleksi:
    ta, sem, kuota, tgl = validate_periode_input(tahun_akademik, semester, kuota_raw, tanggal_str)
    PengaturanSeleksi.query.update({"aktif": False})
    baru = PengaturanSeleksi(
        tahun_akademik=ta,
        semester=sem,
        kuota=kuota,
        tanggal_seleksi=tgl,
        aktif=True,
        parameter_berubah=False,
    )
    db.session.add(baru)
    db.session.commit()
    return baru


def update_active_periode(pengaturan: PengaturanSeleksi, tahun_akademik: str, semester: str, kuota_raw: Any, tanggal_str: str) -> PengaturanSeleksi:
    """
    Memperbarui periode aktif. Jika periode sudah memiliki riwayat seleksi,
    tahun_akademik dan semester tidak boleh diubah agar identitas histori tetap konsisten;
    admin harus membuat periode baru.
    """
    ta, sem, kuota, tgl = validate_periode_input(
        tahun_akademik, semester, kuota_raw, tanggal_str, exclude_id=pengaturan.id
    )
    has_history = VersiSeleksi.query.filter_by(pengaturan_id=pengaturan.id).count() > 0
    if has_history and (ta != pengaturan.tahun_akademik or sem != pengaturan.semester):
        raise ValueError(
            "Periode ini sudah memiliki riwayat seleksi. Tahun akademik dan semester tidak dapat diubah; "
            "gunakan tombol 'Buat Periode Baru' agar histori lama tetap konsisten."
        )

    pengaturan.tahun_akademik = ta
    pengaturan.semester = sem
    pengaturan.kuota = kuota
    pengaturan.tanggal_seleksi = tgl
    db.session.commit()
    return pengaturan


def _get_kriteria_params() -> Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]:
    c1 = Kriteria.query.filter_by(kode="C1").first()
    c2 = Kriteria.query.filter_by(kode="C2").first()
    out = Kriteria.query.filter_by(kode="OUTPUT").first()
    return (
        c1.get_params() if c1 else DEFAULT_C1_PARAMS,
        c2.get_params() if c2 else DEFAULT_C2_PARAMS,
        out.get_params() if out else DEFAULT_OUTPUT_PARAMS,
    )


def compute_seleksi_preview() -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    pengaturan = get_active_pengaturan()
    if not pengaturan:
        raise ValueError("Pengaturan seleksi aktif belum dikonfigurasi.")
    if pengaturan.kuota <= 0:
        raise ValueError("Kuota penerima harus bilangan bulat positif.")

    mahasiswa_all = Mahasiswa.query.filter_by(is_active=True).order_by(Mahasiswa.nim.asc()).all()
    if not mahasiswa_all:
        raise ValueError("Belum ada data mahasiswa aktif untuk diproses.")

    c1_params, c2_params, out_params = _get_kriteria_params()
    candidates: List[Dict[str, Any]] = []

    for m in mahasiswa_all:
        numeric_values = (m.penghasilan_total, m.ipk)
        if (
            isinstance(m.jumlah_tanggungan, bool)
            or not isinstance(m.jumlah_tanggungan, int)
            or m.jumlah_tanggungan <= 0
            or not all(math.isfinite(float(value)) for value in numeric_values)
            or m.penghasilan_total < 0
            or not (0.0 <= m.ipk <= 4.0)
        ):
            raise ValueError(f"Data mahasiswa {m.nim} ({m.nama}) tidak valid.")

        c1_val = m.penghasilan_per_kapita
        c2_val = m.jumlah_tanggungan
        fuzzy_res = evaluate_mamdani(c1_val, c2_val, c1_params, c2_params, out_params)

        prestasi_dicts = [
            {
                "id": p.id,
                "bidang": p.bidang,
                "tingkat": p.tingkat,
                "peringkat": p.peringkat,
                "tanggal": p.tanggal,
                "skor": p.skor,
                "status_verifikasi": p.status_verifikasi,
            }
            for p in m.prestasi_list
        ]
        prestasi_res = compute_student_prestasi_score(prestasi_dicts, pengaturan.tanggal_seleksi)

        s_ipk = normalize_ipk(m.ipk)
        s_prestasi = prestasi_res["skor_prestasi"]
        s_p = compute_priority_score(s_ipk, s_prestasi)
        s_akhir = compute_final_score(fuzzy_res["nilai_ekonomi"], s_p) if fuzzy_res["lolos_ekonomi"] else fuzzy_res["nilai_ekonomi"]
        kat_prioritas = classify_priority(s_akhir)

        candidates.append({
            "mahasiswa_id": m.id,
            "nim": m.nim,
            "nama": m.nama,
            "fakultas": m.fakultas,
            "prodi": m.prodi,
            "penghasilan_total": m.penghasilan_total,
            "penghasilan_per_kapita": c1_val,
            "jumlah_tanggungan": c2_val,
            "ipk": m.ipk,
            "skor_ipk": s_ipk,
            "skor_prestasi": s_prestasi,
            "nilai_ekonomi": fuzzy_res["nilai_ekonomi"],
            "kategori_ekonomi": fuzzy_res["kategori_ekonomi"],
            "lolos_ekonomi": fuzzy_res["lolos_ekonomi"],
            "skor_prioritas": s_p,
            "skor_akhir": s_akhir,
            "kategori_prioritas": kat_prioritas,
            "fuzzy_detail": fuzzy_res,
            "prestasi_dipakai": [
                {
                    "bidang": x["bidang"],
                    "tingkat": x["tingkat"],
                    "peringkat": x["peringkat"],
                    "tanggal": x["tanggal"].isoformat(),
                    "skor": x["skor_dihitung"],
                }
                for x in prestasi_res["prestasi_dipakai"]
            ],
            "parameter_snapshot": {"C1": c1_params, "C2": c2_params, "OUTPUT": out_params},
        })

    ranked, summary = rank_and_apply_quota(candidates, pengaturan.kuota)
    summary["pengaturan_id"] = pengaturan.id
    summary["tahun_akademik"] = pengaturan.tahun_akademik
    summary["semester"] = pengaturan.semester
    summary["tanggal_seleksi"] = pengaturan.tanggal_seleksi.isoformat()
    latest_v = get_latest_versi(pengaturan.id)
    summary["sudah_ada_hasil"] = latest_v is not None
    summary["versi_berikutnya"] = (latest_v.versi_ke + 1) if latest_v else 1
    return ranked, summary


def run_and_save_seleksi(
    admin_username: str = "admin",
    konfirmasi_ulang: bool = False,
    catatan_versi: str = "",
    simulate_error: bool = False,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    pengaturan = get_active_pengaturan()
    if not pengaturan:
        raise ValueError("Pengaturan seleksi aktif tidak ditemukan.")

    latest_v = get_latest_versi(pengaturan.id)
    if latest_v is not None and not konfirmasi_ulang:
        raise ValueError("Periode ini sudah memiliki riwayat seleksi. Konfirmasi seleksi ulang diperlukan untuk membuat versi baru.")

    next_versi_ke = (latest_v.versi_ke + 1) if latest_v else 1
    ranked, summary = compute_seleksi_preview()
    c1_params, c2_params, out_params = _get_kriteria_params()

    try:
        versi = VersiSeleksi(
            pengaturan_id=pengaturan.id,
            versi_ke=next_versi_ke,
            dijalankan_oleh=admin_username,
            tahun_akademik_snapshot=pengaturan.tahun_akademik,
            semester_snapshot=pengaturan.semester,
            metadata_lengkap=True,
            kuota_snapshot=pengaturan.kuota,
            tanggal_seleksi_snapshot=pengaturan.tanggal_seleksi,
            parameter_snapshot_json=json.dumps({"C1": c1_params, "C2": c2_params, "OUTPUT": out_params}),
            bobot_rumus_json=json.dumps(BOBOT_RUMUS_SNAPSHOT),
            catatan_versi=catatan_versi.strip() or (f"Seleksi ulang versi ke-{next_versi_ke}" if next_versi_ke > 1 else "Seleksi awal periode"),
        )
        db.session.add(versi)
        db.session.flush()

        for row in ranked:
            hasil = HasilSeleksi(
                pengaturan_id=pengaturan.id,
                versi_id=versi.id,
                mahasiswa_id=row["mahasiswa_id"],
                nim_snapshot=row["nim"],
                nama_snapshot=row["nama"],
                fakultas_snapshot=row["fakultas"],
                prodi_snapshot=row["prodi"],
                penghasilan_total_snapshot=row["penghasilan_total"],
                penghasilan_per_kapita_snapshot=row["penghasilan_per_kapita"],
                jumlah_tanggungan_snapshot=row["jumlah_tanggungan"],
                ipk_snapshot=row["ipk"],
                skor_ipk=row["skor_ipk"],
                skor_prestasi=row["skor_prestasi"],
                nilai_ekonomi=row["nilai_ekonomi"],
                kategori_ekonomi=row["kategori_ekonomi"],
                lolos_ekonomi=row["lolos_ekonomi"],
                skor_prioritas=row["skor_prioritas"],
                skor_akhir=row["skor_akhir"],
                kategori_prioritas=row["kategori_prioritas"],
                peringkat=row["peringkat"],
                status_penerimaan=row["status_penerimaan"],
                status_sebelum_seri=row["status_penerimaan"] if row["status_penerimaan"] == "Perlu Keputusan Admin (Seri)" else None,
            )
            db.session.add(hasil)
            db.session.flush()

            f_det = row["fuzzy_detail"]
            detail = DetailPerhitungan(
                hasil_id=hasil.id,
                mu_c1_json=json.dumps(f_det["mu_c1"]),
                mu_c2_json=json.dumps(f_det["mu_c2"]),
                aturan_aktif_json=json.dumps(f_det["active_rules"]),
                agregasi_sample_json=json.dumps(f_det["agregasi_sample"]),
                centroid_numerator=f_det["centroid_numerator"],
                centroid_denominator=f_det["centroid_denominator"],
                prestasi_dipakai_json=json.dumps(row["prestasi_dipakai"]),
                parameter_snapshot_json=json.dumps(row["parameter_snapshot"]),
                bobot_rumus_json=json.dumps(BOBOT_RUMUS_SNAPSHOT),
            )
            db.session.add(detail)

        if simulate_error:
            raise RuntimeError("Simulasi kegagalan transaksi untuk pengujian rollback.")

        pengaturan.parameter_berubah = False
        db.session.commit()
        summary["versi_id"] = versi.id
        summary["versi_ke"] = versi.versi_ke
        return ranked, summary
    except Exception:
        db.session.rollback()
        raise


def resolve_tie_decisions(
    versi_id: int,
    decisions: Dict[int, str],
    catatan: str,
    admin_username: str,
    simulate_error: bool = False,
) -> None:
    """
    Validasi menyeluruh SEBELUM mengubah objek database apa pun, lalu simpan dalam satu transaksi atomik.
    """
    # --- FASE 1: VALIDASI MENYELURUH (TANPA MUTASI DB) ---
    if not catatan or not catatan.strip():
        raise ValueError("Catatan keputusan seri wajib diisi.")

    versi = db.session.get(VersiSeleksi, versi_id)
    if not versi:
        raise ValueError("Versi seleksi tidak ditemukan.")

    tie_group = HasilSeleksi.query.filter_by(
        versi_id=versi_id, status_penerimaan="Perlu Keputusan Admin (Seri)"
    ).all()
    if not tie_group:
        raise ValueError("Tidak ada kandidat dengan status menunggu keputusan seri pada versi seleksi ini.")

    if not isinstance(decisions, dict) or not decisions:
        raise ValueError("Keputusan kandidat seri tidak boleh kosong.")

    tie_ids = {h.id for h in tie_group}
    decision_ids = set(decisions.keys())
    extra_ids = decision_ids - tie_ids
    if extra_ids:
        raise ValueError("Terdapat kandidat di luar kelompok nilai seri yang tidak boleh diubah statusnya.")
    missing_ids = tie_ids - decision_ids
    if missing_ids:
        raise ValueError("Seluruh kandidat dalam kelompok nilai seri harus diputuskan sekaligus.")

    for hid, status in decisions.items():
        if status not in ("Penerima", "Cadangan"):
            raise ValueError(f"Status keputusan seri untuk ID {hid} harus 'Penerima' atau 'Cadangan'.")

    penerima_tetap = HasilSeleksi.query.filter_by(
        versi_id=versi_id, status_penerimaan="Penerima"
    ).count()
    sisa_kuota = max(0, versi.kuota_snapshot - penerima_tetap)
    chosen_penerima = sum(1 for v in decisions.values() if v == "Penerima")
    if chosen_penerima > sisa_kuota:
        raise ValueError(f"Jumlah Penerima yang dipilih ({chosen_penerima}) melebihi sisa kuota ({sisa_kuota}).")
    if chosen_penerima != sisa_kuota:
        raise ValueError(f"Jumlah Penerima yang dipilih ({chosen_penerima}) harus tepat sesuai sisa kuota ({sisa_kuota}).")

    # --- FASE 2: MUTASI & COMMIT DALAM SATU TRANSAKSI ATOMIK ---
    now = datetime.utcnow()
    try:
        for h in tie_group:
            h.status_sebelum_seri = h.status_penerimaan
            h.status_penerimaan = decisions[h.id]
            h.catatan_seri = catatan.strip()
            h.diputuskan_oleh = admin_username
            h.waktu_keputusan_seri = now

        if simulate_error:
            raise RuntimeError("Simulasi kegagalan transaksi keputusan seri untuk pengujian rollback.")

        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
