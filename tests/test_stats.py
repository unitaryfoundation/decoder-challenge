import math
import sys
import pathlib

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "evaluator"))
import record_rule  # noqa: E402
import stats  # noqa: E402

MARGIN = record_rule.of("0.2.0").basis_margin


def test_mcnemar_exact_values():
    assert stats.mcnemar_one_sided(0, 0) == 1.0
    assert math.isclose(stats.mcnemar_one_sided(9, 0), 0.5 ** 9)
    # P(Bin(10, 1/2) >= 8) = (45 + 10 + 1) / 1024
    assert math.isclose(stats.mcnemar_one_sided(8, 2), 56 / 1024)
    assert stats.mcnemar_one_sided(0, 5) == 1.0


def test_holm_single_claim_is_tested_at_a_quarter_of_alpha():
    family = {"a": 0.003, "b": 1.0, "c": 1.0, "d": 1.0}
    assert not stats.holm(family, 0.01)["a"]
    family["a"] = 0.0025
    assert stats.holm(family, 0.01)["a"]


def test_holm_steps_down_and_stops():
    r = stats.holm({"a": 0.001, "b": 0.004, "c": 0.02, "d": 0.003}, 0.01)
    # sorted: a 0.001 <= 0.0025, d 0.003 <= 0.00333, b 0.004 <= 0.005, c 0.02 > 0.01
    assert r == {"a": True, "d": True, "b": True, "c": False}
    r = stats.holm({"a": 0.001, "b": 0.009, "c": 0.004, "d": 1.0}, 0.01)
    # a passes at 0.0025, c 0.004 > 0.00333 stops; b is not rejected even though 0.009 < 0.01
    assert r == {"a": True, "b": False, "c": False, "d": False}


def test_wilson_and_clopper_pearson():
    lo, hi = stats.wilson(0, 100)
    assert lo == 0.0 and 0 < hi < 0.05
    assert math.isclose(stats.clopper_pearson_upper(0, 1000), 1 - 0.05 ** (1 / 1000), rel_tol=1e-9)


def test_derived_metrics():
    d = stats.derived(70, 10_000, k=1, rounds=7)
    pb = 70 / 10_000
    assert math.isclose(d["per_round_failure_rate"], 1 - (1 - pb) ** (1 / 7))
    assert math.isclose(d["memory_quop_proxy"], 1 / d["per_round_failure_rate"])
    lo, hi = d["per_round_failure_rate_ci95"]
    assert lo < d["per_round_failure_rate"] < hi


@pytest.mark.parametrize("version, margin", [
    ("0.1.0-draft", None), ("0.1.9", None), ("0.2.0-draft", 0.05), ("0.2.0", 0.05), ("0.10.0", 0.05), ("1.0.0", 0.05),
    ("an older version", None), (None, None),
])
def test_the_basis_margin_starts_at_version_0_2(version, margin):
    assert record_rule.of(version).basis_margin == margin


@pytest.mark.parametrize("claimant, leader, holds", [
    (105, 100, True), (106, 100, False), (21, 20, True), (22, 20, False), (63, 60, True), (64, 60, False),
    (0, 0, True), (1, 0, False), (0, 10, True),
])
def test_a_basis_may_have_at_most_five_percent_more_failures(claimant, leader, holds):
    r = stats.basis_condition({"X": 0, "Z": claimant}, {"X": 50, "Z": leader}, MARGIN)
    assert r["bases"]["X"]["holds"] and r["bases"]["Z"]["holds"] is holds and r["met"] is holds


def test_the_margin_is_exact_at_the_boundary():
    # 5% of a multiple of 20 is a whole number of failures, and rounding must not refuse it.
    for leader in range(20, 200_001, 20):
        for extra, want in ((0, True), (1, False)):
            c = leader + leader // 20 + extra
            assert stats.basis_condition({"X": c}, {"X": leader}, MARGIN)["met"] is want, leader


def test_the_basis_condition_refuses_counts_of_different_bases():
    for c, ld in (({"X": 1}, {"X": 1, "Z": 1}), ({}, {})):
        with pytest.raises(ValueError):
            stats.basis_condition(c, ld, 0.05)
