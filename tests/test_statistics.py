import pytest

from text_to_sql.analysis.statistics import exact_sign_flip, holm_adjust, paired_analysis


def test_exact_sign_flip_counts_all_sign_patterns():
    result = exact_sign_flip([1, 1, 1])
    assert result["exact_denominator"] == 8 and result["exact_numerator"] == 2 and result["p_value"] == 0.25


def test_holm_is_monotone_and_capped():
    assert holm_adjust([0.01, 0.04, 0.03]) == pytest.approx([0.03, 0.06, 0.06])


def records():
    rows = []
    for index in range(12):
        complexity = ("simple", "medium", "complex")[index % 3]
        for condition, correct in zip(("S0", "S1", "S2", "S3"), (1, 2, 3, 5)):
            for repetition in range(1, 6):
                rows.append({"question_id": f"Q{index:03d}", "condition": condition, "repetition": repetition,
                             "complexity": complexity, "execution_accuracy": int(repetition <= correct)})
    return rows


def test_paired_analysis_detects_a_consistent_difference():
    report = paired_analysis(records(), seed=1, permutations_count=2000, bootstrap_count=200)
    s3_s0 = next(c for c in report["contrasts"] if c["contrast"] == "S3 - S0")
    assert s3_s0["difference_pp"] == 80.0 and s3_s0["p_value_holm"] < 0.01
    assert [c["condition"] for c in report["conditions"]] == ["S0", "S1", "S2", "S3"]
