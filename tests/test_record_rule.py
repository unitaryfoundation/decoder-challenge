"""The significance rule's parameters per suite version (evaluator/record_rule.py; RULES.md, "Significant records")."""

import argparse
import json

import numpy as np
import pytest
from scipy.stats import binom

from test_categories import FAST, LIVE, T, TASKS, suite, write_both
from test_evaluator import adjudicate

import categories  # noqa: E402
import evaluate  # noqa: E402
import record_rule  # noqa: E402
import site_limits  # noqa: E402

V02, V03 = record_rule.of("0.2.0"), record_rule.of("0.3.0")


@pytest.mark.parametrize("version, rule", [
    ("0.1.0-draft", (0.01, 0.05, 0.05, True, None)), ("0.1.0", (0.01, 0.05, 0.05, True, None)),
    ("0.2.0", (0.01, 0.05, 0.05, True, 0.05)), ("0.2.7", (0.01, 0.05, 0.05, True, 0.05)),
    ("0.3.0", (0.05, 0.05, 0.03, False, 0.05)), ("0.10.0", (0.05, 0.05, 0.03, False, 0.05)),
    ("1.0.0", (0.05, 0.05, 0.03, False, 0.05)), (None, (0.01, 0.05, 0.05, True, None)),
])
def test_each_suite_version_has_its_rule(version, rule):
    assert tuple(record_rule.of(version))[1:] == rule


def kept_tasks():
    """A 0.3.0 suite in which every old task keeps version 0.2.0, as RULES.md plans it ("From v0.2 to v0.3")."""
    s = suite("0.3.0")
    for t in s["tasks"]:
        t["version"] = "0.2.0"
    return s


def judge(tmp, monkeypatch, s, wins, losses, name=T):
    monkeypatch.setattr(evaluate, "suite", lambda: s)
    write_both(tmp, name, (0.9, 0.9), wins=wins, losses=losses)
    return adjudicate(tmp, "final", tasks=(name,), regime="general")


def set_failures(tmp, claimant, leader, name=T):
    """Give both seeds these failures per basis, so that the reduction differs from write_both's 10%."""
    for stage in "AB":
        p = tmp / f"{name}.{stage}" / "result.json"
        r = json.loads(p.read_text())
        for role, n in (("claimant", claimant), ("leader", leader)):
            d = r["decoders"][role]
            d["pooled"].update(failures=2 * n)
            for b in d["bases"].values():
                b["failures"] = n
        p.write_text(json.dumps(r))


def test_a_task_that_keeps_its_version_is_judged_by_the_suites_rule(tmp_path, monkeypatch):
    # p = 0.0095: over 0.01 / 4 and under 0.05 / 4.
    env = judge(tmp_path, monkeypatch, kept_tasks(), 370, 308)
    assert env["task_version"] == "0.3.0" and env["task_versions"][T] == "0.2.0"
    assert 0.0025 < env["stage_a"][T]["p"] < 0.0125 and env["verdicts"][T]["significant_record"]
    assert (env["family_alpha"], env["bar"], env["bar_on_seed_a"], env["replication_alpha"], env["basis_margin"]) == (
        0.05, 0.03, False, 0.05, 0.05)
    old = judge(tmp_path / "old", monkeypatch, suite("0.2.0"), 370, 308)
    assert not old["stage_a"][T]["holm_rejects"] and not old["verdicts"][T]["significant_record"]


@pytest.mark.parametrize("version, claimant, to_seed_b, record", [
    ("0.2.0", 960, False, False), ("0.3.0", 960, True, True),  # a 4% cut
    ("0.2.0", 950, True, True),
    ("0.3.0", 970, True, True), ("0.3.0", 980, True, False),  # 3% is enough, and 2% is not
])
def test_the_bar_and_where_it_applies(tmp_path, monkeypatch, version, claimant, to_seed_b, record):
    monkeypatch.setattr(evaluate, "suite", lambda: suite(version))
    write_both(tmp_path, FAST, (0.9, 0.9))
    set_failures(tmp_path, claimant, 1000, FAST)
    env = adjudicate(tmp_path, "final", tasks=(FAST,), regime="general")
    v = env["verdicts"][FAST]
    assert env["stage_a"][FAST]["holm_rejects"] and env["stage_a"][FAST]["to_seed_b"] is to_seed_b
    # The same rule holds against the instance_specific leader.
    assert v["significant_record"] is record and v["replaces_instance_specific"] is record


def test_a_v0_2_envelope_records_nothing_new(tmp_path, monkeypatch):
    env = judge(tmp_path, monkeypatch, suite("0.2.0"), 200, 100)
    assert "bar_on_seed_a" not in env and "replication_alpha" not in env
    keys = list(env)
    at = keys.index("family_alpha")
    assert keys[at:at + 4] == ["family_alpha", "bar", "stage_a", "basis_margin"]


@pytest.mark.parametrize("was, later", [("0.1.0", "0.3.0"), ("0.2.0", "0.3.0"), ("0.3.0", "0.2.0")])
def test_a_rescore_uses_the_rule_of_the_version_the_envelope_names(tmp_path, monkeypatch, was, later):
    old = judge(tmp_path, monkeypatch, LIVE if was == "0.1.0" else suite(was), 370, 308)
    monkeypatch.setattr(evaluate, "suite", lambda: suite(later))
    out = tmp_path / "again"
    evaluate.cmd_adjudicate(argparse.Namespace(
        claim=str(tmp_path / "claim.json"), results=str(tmp_path), stage="final", checks=str(tmp_path / "checks.json"),
        out=str(out), rules_version=old["task_version"], family=old["family"]))
    new = json.loads((out / "envelope.json").read_text())
    own = ("task_version", "task_versions", "envelope_sha256")  # the suite's own fields
    assert {k: v for k, v in new.items() if k not in own} == {k: v for k, v in old.items() if k not in own}
    assert new["verdicts"][T]["significant_record"] is (was == "0.3.0")


def test_an_envelope_gives_back_the_rule_it_was_judged_by(tmp_path, monkeypatch):
    for version, s in (("0.1.0", LIVE), ("0.2.0", suite("0.2.0")), ("0.3.0", kept_tasks())):
        env = judge(tmp_path / version, monkeypatch, s, 200, 100)
        assert record_rule.recorded(env) == record_rule.of(version)
    assert categories.families(env["family"])["10x"] == TASKS


# ---------------------------------------------------------------- the minimum detectable effect under it

@pytest.mark.parametrize("failures, r, K", [
    (60, 1.0, 12), (140, 0.3, 12), (170, 1.0, 12), (400, 0.3, 12), (400, 1.0, 19), (1_600, 0.3, 19), (7_000, 1.0, 19)])
def test_the_v0_3_limit_has_80_percent_power_under_the_whole_rule(failures, r, K):
    # The thresholds written out, with the per-basis condition: shape (seed, basis, claim).
    delta, n = site_limits.mde(failures, r, 0.05 / K, V03), 40_000
    rng = np.random.default_rng(1)
    w, lo = (rng.poisson(failures * (r + s * delta) / 4, (2, 2, n)) for s in (1, -1))
    led = w + rng.poisson(failures * (2 - r - delta) / 4, (2, 2, n))
    wins, losses = w.sum(1), lo.sum(1)
    p = binom.sf(wins - 1, wins + losses, 0.5)
    record = ((p[0] <= 0.05 / K) & (p[1] <= 0.05) & ((w - lo).sum((0, 1)) >= 0.03 * led.sum((0, 1)))
              & ((lo - w).sum(0) <= 0.05 * led.sum(0)).all(0))
    assert record.mean() == pytest.approx(0.8, abs=0.025)


def test_the_v0_3_chance_at_the_bar_is_half_and_the_limit_falls_to_the_bar():
    alpha = V03.family_alpha / 19
    assert site_limits.record_power(10**8, 1.0, V03.bar, alpha, V03) == pytest.approx(0.5, abs=1e-3)
    assert site_limits.record_power(10**8, 1.0, 0.05, alpha, V03) == pytest.approx(1, abs=1e-6)
    assert V03.bar < site_limits.mde(10**8, 1.0, alpha, V03) < 0.0302
    at = site_limits.EXACT_UP_TO  # where the exact test gives way to the normal approximation
    for K in (7, 12, 19):
        for r in site_limits.DISCORDANCE:
            assert site_limits.mde(at, r, 0.05 / K, V03) == pytest.approx(site_limits.mde(at + 1, r, 0.05 / K, V03), rel=0.03)


def test_the_new_rule_never_needs_a_larger_cut():
    for failures in (60, 167, 401, 1_043, 4_205, 20_000):
        for r in site_limits.DISCORDANCE:
            for K in (7, 19):
                was, now = (site_limits.mde(failures, r, rule.family_alpha / K, rule) for rule in (V02, V03))
                assert now is not None and (was is None or now < was)
