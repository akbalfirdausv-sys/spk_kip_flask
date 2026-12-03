import math
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from algorithms.fuzzy_mamdani import (
    DEFAULT_C1_PARAMS,
    DEFAULT_C2_PARAMS,
    DEFAULT_OUTPUT_PARAMS,
    FUZZY_RULES,
    triangular_mf,
    trapezoidal_mf,
    fuzzify_c1,
    fuzzify_c2,
    classify_ekonomi,
    evaluate_mamdani,
    validate_mf_params,
)


class TestFuzzyMamdani(unittest.TestCase):
    def test_membership_functions(self):
        self.assertAlmostEqual(triangular_mf(1500000, 750000, 1500000, 2250000), 1.0)
        self.assertAlmostEqual(triangular_mf(1125000, 750000, 1500000, 2250000), 0.5)
        self.assertAlmostEqual(triangular_mf(750000, 750000, 1500000, 2250000), 0.0)
        self.assertAlmostEqual(trapezoidal_mf(500000, 0, 0, 500000, 1000000), 1.0)
        self.assertAlmostEqual(trapezoidal_mf(750000, 0, 0, 500000, 1000000), 0.5)

    def test_fuzzification_c1_and_out_of_range(self):
        res_low = fuzzify_c1(400000)
        self.assertEqual(res_low["Rendah"], 1.0)
        self.assertEqual(res_low["Sedang"], 0.0)

        res_extreme = fuzzify_c1(500000000)
        self.assertEqual(res_extreme["Tinggi"], 1.0)

    def test_fuzzification_c2_integers(self):
        res_few = fuzzify_c2(2)
        self.assertEqual(res_few["Sedikit"], 1.0)
        res_many = fuzzify_c2(12)
        self.assertEqual(res_many["Banyak"], 1.0)

    def test_exact_nine_rules(self):
        self.assertEqual(len(FUZZY_RULES), 9)
        expected = {
            ("Rendah", "Sedikit"): "Layak",
            ("Rendah", "Sedang"): "Sangat Layak",
            ("Rendah", "Banyak"): "Sangat Layak",
            ("Sedang", "Sedikit"): "Dipertimbangkan",
            ("Sedang", "Sedang"): "Layak",
            ("Sedang", "Banyak"): "Sangat Layak",
            ("Tinggi", "Sedikit"): "Tidak Layak",
            ("Tinggi", "Sedang"): "Dipertimbangkan",
            ("Tinggi", "Banyak"): "Layak",
        }
        for r in FUZZY_RULES:
            self.assertEqual(expected[(r["c1"], r["c2"])], r["output"])

    def test_mamdani_max_aggregation_and_centroid_manual_verification(self):
        res = evaluate_mamdani(875000, 4)
        self.assertAlmostEqual(res["mu_c1"]["Rendah"], 0.25, places=4)
        self.assertAlmostEqual(res["mu_c1"]["Sedang"], 0.166667, places=4)
        self.assertEqual(res["mu_c2"]["Sedang"], 1.0)
        self.assertEqual(len(res["active_rules"]), 2)

        grid = [i * 0.1 for i in range(1001)]
        num, den = 0.0, 0.0
        for z in grid:
            mu_sl = min(0.25, trapezoidal_mf(z, *DEFAULT_OUTPUT_PARAMS["Sangat Layak"]["points"]))
            mu_ly = min(0.166667, triangular_mf(z, *DEFAULT_OUTPUT_PARAMS["Layak"]["points"]))
            agg = max(mu_sl, mu_ly)
            num += z * agg
            den += agg
        expected_e = round(num / den, 2)
        self.assertEqual(res["nilai_ekonomi"], expected_e)
        self.assertTrue(res["lolos_ekonomi"])

    def test_classify_ekonomi_boundaries(self):
        self.assertEqual(classify_ekonomi(39.99), "Tidak Layak")
        self.assertEqual(classify_ekonomi(40.0), "Dipertimbangkan")
        self.assertEqual(classify_ekonomi(59.99), "Dipertimbangkan")
        self.assertEqual(classify_ekonomi(60.0), "Layak")
        self.assertEqual(classify_ekonomi(79.99), "Layak")
        self.assertEqual(classify_ekonomi(80.0), "Sangat Layak")

    def test_validate_mf_params_comprehensive(self):
        # Default wajib valid
        self.assertTrue(validate_mf_params(DEFAULT_C1_PARAMS, kode="C1")[0])
        self.assertTrue(validate_mf_params(DEFAULT_C2_PARAMS, kode="C2")[0])
        self.assertTrue(validate_mf_params(DEFAULT_OUTPUT_PARAMS, kode="OUTPUT")[0])

        # Himpunan kurang
        ok, _ = validate_mf_params({"Rendah": {"type": "trap", "points": [0, 0, 500, 1000]}}, kode="C1")
        self.assertFalse(ok)

        # NaN & Infinity ditolak
        bad_nan = dict(DEFAULT_C2_PARAMS)
        bad_nan["Sedang"] = {"type": "tri", "points": [2.0, float("nan"), 6.0]}
        self.assertFalse(validate_mf_params(bad_nan, kode="C2")[0])

        bad_inf = dict(DEFAULT_C2_PARAMS)
        bad_inf["Sedang"] = {"type": "tri", "points": [2.0, 4.0, float("inf")]}
        self.assertFalse(validate_mf_params(bad_inf, kode="C2")[0])

        # Celah antarhimpunan ditolak
        gap_c2 = {
            "Sedikit": {"type": "trap", "points": [0, 0, 1, 2]},
            "Sedang": {"type": "tri", "points": [3, 4, 5]},
            "Banyak": {"type": "trap", "points": [5, 6, 50, 50]},
        }
        self.assertFalse(validate_mf_params(gap_c2, kode="C2")[0])


if __name__ == "__main__":
    unittest.main()
