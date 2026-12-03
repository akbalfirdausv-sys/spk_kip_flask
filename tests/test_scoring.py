import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from algorithms.fuzzy_mamdani import evaluate_mamdani
from algorithms.scoring import (
    get_prestasi_score,
    compute_student_prestasi_score,
    normalize_ipk,
    compute_priority_score,
    compute_final_score,
    classify_priority,
    rank_and_apply_quota,
)


class TestScoringAndRanking(unittest.TestCase):
    def test_prestasi_table_and_filtering_rules(self):
        self.assertEqual(get_prestasi_score("Internasional", "Juara 1"), 100)
        self.assertEqual(get_prestasi_score("Nasional", "Juara 2"), 70)
        self.assertEqual(get_prestasi_score("Kabupaten/Kota", "Peserta"), 20)

        tgl_seleksi = date(2026, 5, 1)
        prestasi_items = [
            {"bidang": "Lomba Coding", "tingkat": "Nasional", "peringkat": "Juara 1", "tanggal": date(2025, 8, 10), "skor": 80, "status_verifikasi": "Terverifikasi"},
            {"bidang": "Olimpiade Matematika", "tingkat": "Provinsi", "peringkat": "Juara 1", "tanggal": date(2024, 3, 15), "skor": 50, "status_verifikasi": "Terverifikasi"},
            {"bidang": "Debat Ilmiah", "tingkat": "Kabupaten/Kota", "peringkat": "Juara 1", "tanggal": date(2023, 6, 1), "skor": 40, "status_verifikasi": "Terverifikasi"},
            {"bidang": "Catur", "tingkat": "Kabupaten/Kota", "peringkat": "Peserta", "tanggal": date(2025, 1, 1), "skor": 20, "status_verifikasi": "Terverifikasi"},
            {"bidang": "Robotik", "tingkat": "Internasional", "peringkat": "Juara 1", "tanggal": date(2025, 1, 1), "skor": 100, "status_verifikasi": "Menunggu"},
            {"bidang": "Karya Tulis", "tingkat": "Internasional", "peringkat": "Juara 1", "tanggal": date(2022, 1, 1), "skor": 100, "status_verifikasi": "Terverifikasi"},
            {"bidang": "Seminar Nasional AI", "tingkat": "Nasional", "peringkat": "Peserta", "tanggal": date(2025, 5, 1), "skor": 40, "status_verifikasi": "Terverifikasi"},
        ]
        res = compute_student_prestasi_score(prestasi_items, tgl_seleksi)
        self.assertEqual(res["skor_prestasi"], round((80 + 50 + 40) / 3, 2))
        self.assertEqual(len(res["prestasi_dipakai"]), 3)
        self.assertEqual(compute_student_prestasi_score([], tgl_seleksi)["skor_prestasi"], 0.0)

    def test_manual_two_stage_scenario_end_to_end(self):
        f_a = evaluate_mamdani(500000, 4)
        s_ipk = normalize_ipk(3.60)
        s_p = compute_priority_score(s_ipk, 80.0)
        s_akhir = compute_final_score(f_a["nilai_ekonomi"], s_p)
        self.assertEqual(s_ipk, 90.0)
        self.assertEqual(s_p, 87.0)
        self.assertTrue(f_a["lolos_ekonomi"])
        self.assertEqual(classify_priority(s_akhir), "Sangat Layak")

    def test_tie_at_before_and_after_quota_boundary(self):
        # 1. Seri tepat pada batas kuota (kuota=2, rank 2 & 3 sama 82.0)
        candidates_at = [
            {"nim": "001", "nama": "A", "nilai_ekonomi": 90.0, "ipk": 3.8, "lolos_ekonomi": True, "skor_akhir": 88.0},
            {"nim": "002", "nama": "B", "nilai_ekonomi": 85.0, "ipk": 3.7, "lolos_ekonomi": True, "skor_akhir": 82.0},
            {"nim": "003", "nama": "C", "nilai_ekonomi": 80.0, "ipk": 3.9, "lolos_ekonomi": True, "skor_akhir": 82.0},
            {"nim": "004", "nama": "D", "nilai_ekonomi": 30.0, "ipk": 3.95, "lolos_ekonomi": False, "skor_akhir": 30.0},
        ]
        ranked_at, summary_at = rank_and_apply_quota(candidates_at, kuota=2)
        self.assertTrue(summary_at["ada_seri"])
        status_at = {r["nim"]: r["status_penerimaan"] for r in ranked_at}
        self.assertEqual(status_at["001"], "Penerima")
        self.assertEqual(status_at["002"], "Perlu Keputusan Admin (Seri)")
        self.assertEqual(status_at["003"], "Perlu Keputusan Admin (Seri)")
        self.assertEqual(status_at["004"], "Tidak Terpilih")

        # 2. Seri sebelum batas kuota (kuota=3, rank 1 & 2 sama 88.0, rank 3 = 82.0, rank 4 = 75.0)
        candidates_before = [
            {"nim": "001", "nama": "A", "nilai_ekonomi": 90.0, "ipk": 3.8, "lolos_ekonomi": True, "skor_akhir": 88.0},
            {"nim": "002", "nama": "B", "nilai_ekonomi": 89.0, "ipk": 3.8, "lolos_ekonomi": True, "skor_akhir": 88.0},
            {"nim": "003", "nama": "C", "nilai_ekonomi": 85.0, "ipk": 3.7, "lolos_ekonomi": True, "skor_akhir": 82.0},
            {"nim": "004", "nama": "D", "nilai_ekonomi": 78.0, "ipk": 3.5, "lolos_ekonomi": True, "skor_akhir": 75.0},
        ]
        ranked_before, summary_before = rank_and_apply_quota(candidates_before, kuota=3)
        self.assertFalse(summary_before["ada_seri"])
        status_before = {r["nim"]: r["status_penerimaan"] for r in ranked_before}
        self.assertEqual(status_before["001"], "Penerima")
        self.assertEqual(status_before["002"], "Penerima")
        self.assertEqual(status_before["003"], "Penerima")
        self.assertEqual(status_before["004"], "Cadangan")

        # 3. Seri setelah batas kuota (kuota=1, rank 1 = 88.0, rank 2 & 3 sama 82.0)
        ranked_after, summary_after = rank_and_apply_quota(candidates_at, kuota=1)
        self.assertFalse(summary_after["ada_seri"])
        status_after = {r["nim"]: r["status_penerimaan"] for r in ranked_after}
        self.assertEqual(status_after["001"], "Penerima")
        self.assertEqual(status_after["002"], "Cadangan")
        self.assertEqual(status_after["003"], "Cadangan")


if __name__ == "__main__":
    unittest.main()
