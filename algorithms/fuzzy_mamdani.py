"""
Modul Algoritma Fuzzy Mamdani (2 Kriteria Ekonomi: C1 Penghasilan per Kapita, C2 Jumlah Tanggungan).
Menggunakan:
1. Fuzzifikasi (Trapesium & Segitiga)
2. Evaluasi Aturan (Operator AND = MIN) pada tepat 9 aturan IF-THEN
3. Implikasi (MIN)
4. Agregasi (MAX) pada universe diskrit 0..100 (1001 titik, resolusi 0.1)
5. Defuzzifikasi (Centroid diskrit: E = sum(z * mu_agg(z)) / sum(mu_agg(z)))
"""

import math
from typing import Dict, List, Any, Tuple, Optional


DEFAULT_C1_PARAMS = {
    "Rendah": {"type": "trap", "points": [0.0, 0.0, 500000.0, 1000000.0]},
    "Sedang": {"type": "tri", "points": [750000.0, 1500000.0, 2250000.0]},
    "Tinggi": {"type": "trap", "points": [1750000.0, 2500000.0, 100000000.0, 100000000.0]},
}

DEFAULT_C2_PARAMS = {
    "Sedikit": {"type": "trap", "points": [0.0, 0.0, 2.0, 3.0]},
    "Sedang": {"type": "tri", "points": [2.0, 4.0, 6.0]},
    "Banyak": {"type": "trap", "points": [5.0, 6.0, 50.0, 50.0]},
}

DEFAULT_OUTPUT_PARAMS = {
    "Tidak Layak": {"type": "trap", "points": [0.0, 0.0, 20.0, 40.0]},
    "Dipertimbangkan": {"type": "tri", "points": [25.0, 45.0, 65.0]},
    "Layak": {"type": "tri", "points": [55.0, 70.0, 85.0]},
    "Sangat Layak": {"type": "trap", "points": [75.0, 90.0, 100.0, 100.0]},
}

EXPECTED_SETS = {
    "C1": ["Rendah", "Sedang", "Tinggi"],
    "C2": ["Sedikit", "Sedang", "Banyak"],
    "OUTPUT": ["Tidak Layak", "Dipertimbangkan", "Layak", "Sangat Layak"],
}

FUZZY_RULES: List[Dict[str, str]] = [
    {"id": "R1", "c1": "Rendah", "c2": "Sedikit", "output": "Layak"},
    {"id": "R2", "c1": "Rendah", "c2": "Sedang", "output": "Sangat Layak"},
    {"id": "R3", "c1": "Rendah", "c2": "Banyak", "output": "Sangat Layak"},
    {"id": "R4", "c1": "Sedang", "c2": "Sedikit", "output": "Dipertimbangkan"},
    {"id": "R5", "c1": "Sedang", "c2": "Sedang", "output": "Layak"},
    {"id": "R6", "c1": "Sedang", "c2": "Banyak", "output": "Sangat Layak"},
    {"id": "R7", "c1": "Tinggi", "c2": "Sedikit", "output": "Tidak Layak"},
    {"id": "R8", "c1": "Tinggi", "c2": "Sedang", "output": "Dipertimbangkan"},
    {"id": "R9", "c1": "Tinggi", "c2": "Banyak", "output": "Layak"},
]


def triangular_mf(x: float, a: float, b: float, c: float) -> float:
    """Fungsi keanggotaan segitiga dengan penanganan batas datar."""
    if x <= a or x >= c:
        if a == b and x == a:
            return 1.0
        if b == c and x == c:
            return 1.0
        return 0.0
    if x == b:
        return 1.0
    if x < b:
        return (x - a) / (b - a) if b > a else 1.0
    return (c - x) / (c - b) if c > b else 1.0


def trapezoidal_mf(x: float, a: float, b: float, c: float, d: float) -> float:
    """Fungsi keanggotaan trapesium (termasuk bahu kiri a==b dan bahu kanan c==d)."""
    if x < a or x > d:
        return 0.0
    if b <= x <= c:
        return 1.0
    if a <= x < b:
        return (x - a) / (b - a) if b > a else 1.0
    if c < x <= d:
        return (d - x) / (d - c) if d > c else 1.0
    return 0.0


def compute_membership(x: float, spec: Dict[str, Any]) -> float:
    """Menghitung derajat keanggotaan berdasarkan spesifikasi kurva."""
    pts = spec["points"]
    if spec["type"] == "tri":
        return round(float(triangular_mf(x, pts[0], pts[1], pts[2])), 6)
    elif spec["type"] == "trap":
        return round(float(trapezoidal_mf(x, pts[0], pts[1], pts[2], pts[3])), 6)
    raise ValueError(f"Tipe fungsi keanggotaan tidak dikenal: {spec['type']}")


def validate_mf_params(
    params: Dict[str, Dict[str, Any]],
    kode: Optional[str] = None,
    allow_negative: bool = False,
) -> Tuple[bool, str]:
    """
    Validasi ketat parameter fungsi keanggotaan:
    1. Seluruh himpunan wajib tersedia dan nama himpunan valid.
    2. Jenis kurva (tri/trap) sesuai jumlah titik.
    3. Seluruh parameter berupa angka valid (bukan bool, NaN, atau Infinity).
    4. Urutan titik menaik dan rentang himpunan tidak kosong.
    5. Pemeriksaan celah antarhimpunan berdekatan agar seluruh domain tercakup.
    """
    if not isinstance(params, dict) or not params:
        return False, "Parameter harus berupa objek JSON yang tidak kosong."

    if kode and kode in EXPECTED_SETS:
        expected = EXPECTED_SETS[kode]
        missing = [s for s in expected if s not in params]
        extra = [s for s in params if s not in expected]
        if missing:
            return False, f"Himpunan wajib untuk {kode} belum lengkap: {', '.join(missing)}."
        if extra:
            return False, f"Nama himpunan tidak valid untuk {kode}: {', '.join(extra)}."

    for name, spec in params.items():
        if not isinstance(spec, dict):
            return False, f"Konfigurasi himpunan '{name}' harus berupa objek."
        mtype = spec.get("type")
        pts = spec.get("points")
        if mtype not in ("tri", "trap"):
            return False, f"Tipe kurva pada '{name}' harus 'tri' atau 'trap'."
        if not isinstance(pts, list):
            return False, f"Titik parameter pada '{name}' harus berupa daftar angka."
        if mtype == "tri" and len(pts) != 3:
            return False, f"Himpunan '{name}' (segitiga) harus memiliki tepat 3 titik."
        if mtype == "trap" and len(pts) != 4:
            return False, f"Himpunan '{name}' (trapesium) harus memiliki tepat 4 titik."

        for p in pts:
            if isinstance(p, bool) or not isinstance(p, (int, float)):
                return False, f"Semua titik pada '{name}' harus berupa angka valid."
            if math.isnan(p) or math.isinf(p):
                return False, f"Titik pada '{name}' tidak boleh bernilai NaN atau Infinity."
            if not allow_negative and p < 0:
                return False, f"Himpunan '{name}' tidak boleh memiliki nilai negatif."

        for i in range(len(pts) - 1):
            if pts[i] > pts[i + 1]:
                return False, f"Titik pada himpunan '{name}' harus berurutan menaik."
        if pts[0] >= pts[-1]:
            return False, f"Rentang himpunan '{name}' tidak boleh kosong (batas awal harus < batas akhir)."

    # Cek tidak ada celah antarhimpunan berurutan jika kode diketahui
    if kode and kode in EXPECTED_SETS:
        ordered_names = EXPECTED_SETS[kode]
        for i in range(len(ordered_names) - 1):
            curr_name = ordered_names[i]
            next_name = ordered_names[i + 1]
            curr_end = params[curr_name]["points"][-1]
            next_start = params[next_name]["points"][0]
            if next_start > curr_end:
                return (
                    False,
                    f"Terdapat celah (gap) antara himpunan '{curr_name}' (akhir {curr_end}) "
                    f"dan '{next_name}' (awal {next_start}). Himpunan bersebelahan harus bersentuhan atau beririsan.",
                )
        if kode == "OUTPUT":
            first_start = params[ordered_names[0]]["points"][0]
            last_end = params[ordered_names[-1]]["points"][-1]
            if first_start > 0 or last_end < 100:
                return False, "Himpunan OUTPUT harus mencakup seluruh rentang 0 sampai 100."

    return True, "Valid"


def fuzzify_c1(c1_value: float, c1_params: Dict[str, Dict[str, Any]] = None) -> Dict[str, float]:
    """Fuzzifikasi C1 (Penghasilan per Kapita). Menangani nilai di luar rentang normal secara konsisten."""
    params = c1_params or DEFAULT_C1_PARAMS
    x = float(c1_value)
    if not math.isfinite(x):
        raise ValueError("Penghasilan per kapita harus berupa angka finite.")
    x = max(0.0, x)
    rendah_min = params["Rendah"]["points"][0]
    tinggi_max = params["Tinggi"]["points"][-1]
    x_eval = min(max(x, rendah_min), tinggi_max)
    return {k: compute_membership(x_eval, v) for k, v in params.items()}


def fuzzify_c2(c2_value: int, c2_params: Dict[str, Dict[str, Any]] = None) -> Dict[str, float]:
    """Fuzzifikasi C2 (Jumlah Tanggungan, bilangan bulat positif)."""
    params = c2_params or DEFAULT_C2_PARAMS
    if isinstance(c2_value, bool):
        raise ValueError("Jumlah tanggungan harus bilangan bulat positif.")
    x = float(c2_value)
    if not math.isfinite(x) or not x.is_integer() or x < 1:
        raise ValueError("Jumlah tanggungan harus bilangan bulat positif.")
    x = max(1.0, x)
    sedikit_min = params["Sedikit"]["points"][0]
    banyak_max = params["Banyak"]["points"][-1]
    x_eval = min(max(x, sedikit_min), banyak_max)
    return {k: compute_membership(x_eval, v) for k, v in params.items()}


def classify_ekonomi(e_value: float) -> str:
    """Klasifikasi nilai crisp E (0-100)."""
    if e_value < 40.0:
        return "Tidak Layak"
    if e_value < 60.0:
        return "Dipertimbangkan"
    if e_value < 80.0:
        return "Layak"
    return "Sangat Layak"


def evaluate_mamdani(
    c1_value: float,
    c2_value: int,
    c1_params: Dict[str, Dict[str, Any]] = None,
    c2_params: Dict[str, Dict[str, Any]] = None,
    output_params: Dict[str, Dict[str, Any]] = None,
    num_points: int = 1001,
) -> Dict[str, Any]:
    """
    Menjalankan inferensi Fuzzy Mamdani lengkap:
    - Fuzzifikasi C1 & C2
    - Evaluasi 9 aturan (AND = MIN)
    - Implikasi (MIN) pada kurva output
    - Agregasi (MAX) pada universe diskrit [0, 100]
    - Defuzzifikasi Centroid
    """
    if isinstance(num_points, bool) or not isinstance(num_points, int) or num_points < 2:
        raise ValueError("num_points harus bilangan bulat minimal 2.")
    out_p = output_params or DEFAULT_OUTPUT_PARAMS
    mu_c1 = fuzzify_c1(c1_value, c1_params)
    mu_c2 = fuzzify_c2(c2_value, c2_params)

    step = 100.0 / (num_points - 1)
    z_grid = [round(i * step, 4) for i in range(num_points)]
    mu_agg = [0.0] * num_points

    rule_details = []
    active_rules = []

    for rule in FUZZY_RULES:
        m1 = mu_c1[rule["c1"]]
        m2 = mu_c2[rule["c2"]]
        alpha = min(m1, m2)
        out_label = rule["output"]
        out_spec = out_p[out_label]

        rule_info = {
            "id": rule["id"],
            "c1_set": rule["c1"],
            "c2_set": rule["c2"],
            "mu_c1": m1,
            "mu_c2": m2,
            "alpha": round(alpha, 6),
            "output_set": out_label,
        }
        rule_details.append(rule_info)

        if alpha > 0.0:
            active_rules.append(rule_info)
            for idx, z in enumerate(z_grid):
                mu_out_z = compute_membership(z, out_spec)
                implied = min(alpha, mu_out_z)
                if implied > mu_agg[idx]:
                    mu_agg[idx] = implied

    numerator = sum(z * m for z, m in zip(z_grid, mu_agg))
    denominator = sum(mu_agg)
    e_crisp = round(numerator / denominator, 4) if denominator > 0 else 0.0
    kategori_ekonomi = classify_ekonomi(e_crisp)
    lolos_ekonomi = e_crisp >= 60.0

    agg_sample = [
        {"z": z_grid[i], "mu": round(mu_agg[i], 4)}
        for i in range(0, num_points, 50)
    ]

    return {
        "c1_input": round(float(c1_value), 2),
        "c2_input": int(c2_value),
        "mu_c1": mu_c1,
        "mu_c2": mu_c2,
        "rules_all": rule_details,
        "active_rules": active_rules,
        "num_points": num_points,
        "resolution": step,
        "centroid_numerator": round(numerator, 6),
        "centroid_denominator": round(denominator, 6),
        "nilai_ekonomi": round(e_crisp, 2),
        "kategori_ekonomi": kategori_ekonomi,
        "lolos_ekonomi": lolos_ekonomi,
        "agregasi_sample": agg_sample,
    }
