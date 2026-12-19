"""The statistics of the significance rule (RULES.md), with exact arithmetic where it matters.

- wilson: a two-sided 95% Wilson interval for a failure rate;
- clopper_pearson_upper: the one-sided 95% upper bound, used at zero failures;
- mcnemar_one_sided: the exact one-sided paired test that the claimant fails
  less often than the leader on the same shots;
- holm: Holm–Bonferroni over a fixed family, returning which tests reject;
- derived: the per-round failure rate and the memory quop proxy, reported only.
"""

import math

from scipy.stats import beta, binom

Z95 = 1.959963984540054


def wilson(failures, shots, z=Z95):
    if shots == 0:
        return (0.0, 1.0)
    p = failures / shots
    den = 1 + z * z / shots
    mid = (p + z * z / (2 * shots)) / den
    half = z * math.sqrt(p * (1 - p) / shots + z * z / (4 * shots * shots)) / den
    lo = 0.0 if failures == 0 else max(0.0, mid - half)
    hi = 1.0 if failures == shots else min(1.0, mid + half)
    return (lo, hi)


def clopper_pearson_upper(failures, shots, alpha=0.05):
    """One-sided (1 - alpha) upper bound on a binomial rate."""
    if shots == 0 or failures >= shots:
        return 1.0
    return float(beta.ppf(1 - alpha, failures + 1, shots - failures))


def mcnemar_one_sided(wins, losses):
    """p-value for H0: the claimant is no better than the leader.

    wins: shots the leader fails and the claimant gets right; losses: the
    reverse. Under H0 each discordant shot is a win with probability at most
    1/2, so p = P(Binomial(wins + losses, 1/2) >= wins).
    """
    n = wins + losses
    if n == 0:
        return 1.0
    return float(binom.sf(wins - 1, n, 0.5))


def holm(pvalues, alpha):
    """Holm–Bonferroni step-down. pvalues: {name: p}. Returns {name: rejected}."""
    order = sorted(pvalues, key=lambda k: (pvalues[k], k))
    m = len(order)
    rejected = {k: False for k in pvalues}
    for i, k in enumerate(order):
        if pvalues[k] <= alpha / (m - i):
            rejected[k] = True
        else:
            break
    return rejected


def relative_reduction(claimant_failures, leader_failures):
    if leader_failures == 0:
        return None
    return 1 - claimant_failures / leader_failures


def derived(failures, shots, k, rounds):
    """Per-round failure rate e_r = 1 - (1 - P_B)^(1/R) and memory quop proxy Q = k / e_r.

    Intervals come from transforming the Wilson endpoints (the one-sided
    Clopper–Pearson bound at zero failures). Both are reported, never ranked.
    """
    def er(pb):
        return 1 - (1 - pb) ** (1 / rounds)

    pb = failures / shots if shots else None
    lo, hi = wilson(failures, shots)
    if failures == 0:
        lo, hi = 0.0, clopper_pearson_upper(failures, shots)
    e, e_lo, e_hi = (er(pb) if pb is not None else None), er(lo), er(hi)
    q = (k / e) if e else None
    return {"per_round_failure_rate": e, "per_round_failure_rate_ci95": [e_lo, e_hi],
            "memory_quop_proxy": q, "memory_quop_proxy_ci95": [k / e_hi if e_hi else None, k / e_lo if e_lo else None],
            "assumptions": f"R = {rounds} rounds, k = {k} logical qubits, independent rounds; reported only"}
