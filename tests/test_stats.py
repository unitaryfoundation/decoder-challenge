import math
import sys
import pathlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "evaluator"))
import stats  # noqa: E402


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
