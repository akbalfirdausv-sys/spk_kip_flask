import math
from datetime import date

import pytest

from algorithms.fuzzy_mamdani import evaluate_mamdani, fuzzify_c1, fuzzify_c2
from algorithms.scoring import (
    classify_priority,
    compute_final_score,
    compute_priority_score,
    compute_student_prestasi_score,
    normalize_ipk,
    rank_and_apply_quota,
)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_fuzzy_rejects_non_finite_economic_input(value):
    with pytest.raises(ValueError):
        fuzzify_c1(value)


@pytest.mark.parametrize("value", [0, -1, 1.5, float("nan"), float("inf"), True])
def test_fuzzy_rejects_invalid_dependents(value):
    with pytest.raises(ValueError):
        fuzzify_c2(value)


@pytest.mark.parametrize("points", [0, 1, 1.5, True])
def test_mamdani_requires_valid_universe_resolution(points):
    with pytest.raises(ValueError):
        evaluate_mamdani(500000, 3, num_points=points)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_scoring_rejects_non_finite_ipk_and_scores(value):
    with pytest.raises(ValueError):
        normalize_ipk(value)
    with pytest.raises(ValueError):
        compute_priority_score(90, value)
    with pytest.raises(ValueError):
        compute_final_score(70, value)
    with pytest.raises(ValueError):
        classify_priority(value)


def test_prestasi_score_comes_from_official_matrix_not_stored_cache():
    item = {
        "bidang": "Kompetisi Sains", "tingkat": "Nasional", "peringkat": "Juara 1",
        "tanggal": date(2025, 1, 1), "status_verifikasi": "Terverifikasi", "skor": 1,
    }
    result = compute_student_prestasi_score([item], date(2026, 1, 1))
    assert result["skor_prestasi"] == 80.0


def test_prestasi_invalid_level_or_rank_is_rejected():
    base = {
        "bidang": "Kompetisi Sains", "tingkat": "Tidak Valid", "peringkat": "Juara 1",
        "tanggal": date(2025, 1, 1), "status_verifikasi": "Terverifikasi", "skor": 80,
    }
    with pytest.raises(ValueError):
        compute_student_prestasi_score([base], date(2026, 1, 1))


def test_rank_rejects_invalid_quota_and_candidate_scores():
    with pytest.raises(ValueError):
        rank_and_apply_quota([], -1)
    candidate = {
        "nim": "001", "nama": "A", "nilai_ekonomi": 80,
        "lolos_ekonomi": True, "skor_akhir": math.nan,
    }
    with pytest.raises(ValueError):
        rank_and_apply_quota([candidate], 1)
