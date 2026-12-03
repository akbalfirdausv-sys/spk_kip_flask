"""
Modul Perhitungan Tahap Kedua (Skor Prestasi, Normalisasi IPK, Skor Prioritas,
Skor Akhir, Klasifikasi Prioritas, serta Pemeringkatan Kuota & Penanganan Seri).
"""

from datetime import date
import math
from typing import List, Dict, Any, Tuple


PRESTASI_SCORE_TABLE: Dict[str, Dict[str, int]] = {
    "Kabupaten/Kota": {"Peserta": 20, "Finalis": 25, "Juara 3": 30, "Juara 2": 35, "Juara 1": 40},
    "Provinsi": {"Peserta": 30, "Finalis": 35, "Juara 3": 40, "Juara 2": 45, "Juara 1": 50},
    "Nasional": {"Peserta": 40, "Finalis": 50, "Juara 3": 60, "Juara 2": 70, "Juara 1": 80},
    "Internasional": {"Peserta": 60, "Finalis": 70, "Juara 3": 80, "Juara 2": 90, "Juara 1": 100},
}

NON_COMPETITIVE_TYPES = {"seminar", "webinar", "pelatihan", "workshop"}


def get_prestasi_score(tingkat: str, peringkat: str) -> int:
    """Mengambil skor prestasi dari tabel resmi."""
    if tingkat not in PRESTASI_SCORE_TABLE:
        raise ValueError(f"Tingkat prestasi tidak valid: {tingkat}")
    if peringkat not in PRESTASI_SCORE_TABLE[tingkat]:
        raise ValueError(f"Peringkat prestasi tidak valid: {peringkat}")
    return PRESTASI_SCORE_TABLE[tingkat][peringkat]


def is_within_three_years(tanggal_prestasi: date, tanggal_seleksi: date) -> bool:
    """Memeriksa apakah prestasi diperoleh dalam 3 tahun terakhir dari tanggal seleksi."""
    try:
        batas = tanggal_seleksi.replace(year=tanggal_seleksi.year - 3)
    except ValueError:
        batas = tanggal_seleksi.replace(year=tanggal_seleksi.year - 3, day=28)
    return batas <= tanggal_prestasi <= tanggal_seleksi


def compute_student_prestasi_score(
    prestasi_list: List[Dict[str, Any]],
    tanggal_seleksi: date,
) -> Dict[str, Any]:
    """
    Menghitung skor prestasi mahasiswa:
    - Hanya status 'Terverifikasi'
    - Tidak termasuk seminar/webinar/pelatihan
    - Diperoleh dalam 3 tahun terakhir dari tanggal_seleksi
    - Maksimal 3 skor tertinggi dirata-rata; 0 jika tidak ada yang memenuhi syarat
    """
    eligible = []
    for p in prestasi_list:
        if p.get("status_verifikasi") != "Terverifikasi":
            continue
        bidang = (p.get("bidang") or "").strip().lower()
        if any(nc in bidang for nc in NON_COMPETITIVE_TYPES):
            continue
        tgl = p.get("tanggal")
        if tgl is None or not is_within_three_years(tgl, tanggal_seleksi):
            continue
        # Nilai selalu dihitung dari matriks resmi tingkat/peringkat. Kolom skor
        # tersimpan hanya cache historis dan tidak boleh mengubah aturan penilaian.
        score_value = float(get_prestasi_score(p["tingkat"], p["peringkat"]))
        eligible.append({**p, "skor_dihitung": score_value})

    eligible.sort(key=lambda x: x["skor_dihitung"], reverse=True)
    top3 = eligible[:3]
    if not top3:
        return {"skor_prestasi": 0.0, "prestasi_dipakai": []}

    avg_score = round(sum(x["skor_dihitung"] for x in top3) / len(top3), 2)
    return {"skor_prestasi": avg_score, "prestasi_dipakai": top3}


def normalize_ipk(ipk: float) -> float:
    """S_IPK = (IPK / 4.00) * 100."""
    val = float(ipk)
    if not math.isfinite(val):
        raise ValueError("IPK harus berupa angka finite.")
    val = max(0.0, min(4.0, val))
    return round((val / 4.0) * 100.0, 2)


def compute_priority_score(s_ipk: float, s_prestasi: float) -> float:
    """S_P = (0.7 * S_IPK) + (0.3 * S_Prestasi)."""
    ipk_score, achievement_score = float(s_ipk), float(s_prestasi)
    if not all(math.isfinite(v) and 0.0 <= v <= 100.0 for v in (ipk_score, achievement_score)):
        raise ValueError("Skor IPK dan prestasi harus finite dan berada pada rentang 0 sampai 100.")
    return round((0.7 * ipk_score) + (0.3 * achievement_score), 2)


def compute_final_score(e_value: float, s_p: float) -> float:
    """S_Akhir = (0.7 * E) + (0.3 * S_P)."""
    economy_score, priority_score = float(e_value), float(s_p)
    if not all(math.isfinite(v) and 0.0 <= v <= 100.0 for v in (economy_score, priority_score)):
        raise ValueError("Nilai ekonomi dan skor prioritas harus finite dan berada pada rentang 0 sampai 100.")
    return round((0.7 * economy_score) + (0.3 * priority_score), 2)


def classify_priority(s_akhir: float) -> str:
    """Kategori prioritas berdasarkan S_Akhir."""
    s_akhir = float(s_akhir)
    if not math.isfinite(s_akhir) or not 0.0 <= s_akhir <= 100.0:
        raise ValueError("Skor akhir harus finite dan berada pada rentang 0 sampai 100.")
    if s_akhir >= 80.0:
        return "Sangat Layak"
    if s_akhir >= 60.0:
        return "Layak"
    return "Dipertimbangkan"


def rank_and_apply_quota(
    candidates: List[Dict[str, Any]],
    kuota: int,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    Memisahkan kandidat berdasarkan syarat ekonomi (E >= 60), mengurutkan yang lolos
    berdasarkan S_Akhir tertinggi, dan menerapkan kuota tanpa pengurutan tersembunyi
    untuk menghilangkan kondisi seri pada batas kuota.
    """
    if isinstance(kuota, bool) or not isinstance(kuota, int) or kuota < 0:
        raise ValueError("Kuota harus berupa bilangan bulat non-negatif.")
    for candidate in candidates:
        score = float(candidate["skor_akhir"])
        economy = float(candidate["nilai_ekonomi"])
        if not math.isfinite(score) or not 0.0 <= score <= 100.0:
            raise ValueError("Setiap skor akhir kandidat harus finite dan berada pada rentang 0 sampai 100.")
        if not math.isfinite(economy) or not 0.0 <= economy <= 100.0:
            raise ValueError("Setiap nilai ekonomi kandidat harus finite dan berada pada rentang 0 sampai 100.")
    lolos = [c for c in candidates if c["lolos_ekonomi"]]
    gugur = [c for c in candidates if not c["lolos_ekonomi"]]

    # Urutkan hanya berdasarkan S_Akhir tertinggi
    lolos.sort(key=lambda c: c["skor_akhir"], reverse=True)
    gugur.sort(key=lambda c: c["nilai_ekonomi"], reverse=True)

    ada_seri = False
    seri_score = None
    seri_info: List[Dict[str, Any]] = []

    if kuota > 0 and len(lolos) > kuota:
        cutoff_score = lolos[kuota - 1]["skor_akhir"]
        next_score = lolos[kuota]["skor_akhir"]
        if cutoff_score == next_score:
            ada_seri = True
            seri_score = cutoff_score
            seri_info = [
                {
                    "mahasiswa_id": c.get("mahasiswa_id"),
                    "nim": c["nim"],
                    "nama": c["nama"],
                    "skor_akhir": c["skor_akhir"],
                    "nilai_ekonomi": c["nilai_ekonomi"],
                    "ipk": c["ipk"],
                }
                for c in lolos
                if c["skor_akhir"] == cutoff_score
            ]

    ranked: List[Dict[str, Any]] = []
    for idx, c in enumerate(lolos, start=1):
        c_copy = dict(c)
        c_copy["peringkat"] = idx
        if kuota == 0:
            c_copy["status_penerimaan"] = "Cadangan"
        elif ada_seri and c["skor_akhir"] == seri_score:
            c_copy["status_penerimaan"] = "Perlu Keputusan Admin (Seri)"
        elif idx <= kuota:
            c_copy["status_penerimaan"] = "Penerima"
        else:
            c_copy["status_penerimaan"] = "Cadangan"
        ranked.append(c_copy)

    for c in gugur:
        c_copy = dict(c)
        c_copy["peringkat"] = None
        c_copy["status_penerimaan"] = "Tidak Terpilih"
        ranked.append(c_copy)

    summary = {
        "total": len(candidates),
        "lolos_ekonomi": len(lolos),
        "tidak_layak_ekonomi": len(gugur),
        "kuota": kuota,
        "ada_seri": ada_seri,
        "seri_skor": seri_score,
        "seri_kandidat": seri_info,
    }
    return ranked, summary
