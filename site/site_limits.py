"""How small an improvement each task's shot budget can detect.

The board's task cards and `cli/decoder.py targets` both print these figures, from this one
implementation. They are for information and never change a verdict (RULES.md, "Shot budgets").
Standard library only, like the rest of the site build.
"""

import functools
import math
from statistics import NormalDist

from site_data import draft_baseline, family_size, freeze_shots, leader, method_name, task_budget, task_result

# The significance rule (RULES.md, "Significant records"): one claimed task in the Holm family of 4
# at family-wise 0.01 (a time category's own family from suite version 0.2: alpha_a), the 5% effect-size bar on seed A and on A and B pooled, and seed B at 0.05.
FAMILY_ALPHA = 0.01
ALPHA_A = FAMILY_ALPHA / 4
ALPHA_B = 0.05
EFFECT_BAR = 0.05
BASIS_MARGIN = 0.05  # from suite version 0.2: at most this much worse than the record in either basis (evaluator/stats.py)
POWER = 0.8
DISCORDANCE = (0.3, 1.0)
# Up to this many expected leader failures the exact test is used. There the 5% bar adds nothing: the
# exact test needs at least 9 net wins on seed A and 5 on seed B, and 14 is 5% of 2 x 140.
EXACT_UP_TO = 140


def alpha_a(board, task):
    """The seed-A level of a claim on one task alone: 0.01 over the ranked tasks of its time category."""
    return FAMILY_ALPHA / family_size(board, task)


@functools.lru_cache(maxsize=None)
def wins_needed(losses, alpha):
    """The fewest wins at which the one-sided exact McNemar test (evaluator/stats.py) rejects at alpha."""
    wins = losses
    while True:
        n = wins + losses
        if sum(math.comb(n, k) for k in range(losses + 1)) <= alpha * 2 ** n:
            return wins
        wins += 1


def poisson(mean, upto):
    """P(0), ..., P(upto) of a Poisson variable."""
    out = [math.exp(-mean)]
    for k in range(1, upto + 1):
        out.append(out[-1] * mean / k)
    return out


def exact_power(failures, r, delta, alpha):
    """Probability that one seed's exact test rejects, with (r + delta)F/2 wins and (r - delta)F/2 losses
    expected, each a Poisson count (failures are rare among the shots)."""
    wins, losses = failures * (r + delta) / 2, failures * (r - delta) / 2
    p_loss = poisson(losses, int(losses + 9 * losses ** 0.5 + 9))
    p_win = poisson(wins, wins_needed(len(p_loss) - 1, alpha))
    below = [0.0]  # below[w] = P(fewer than w wins)
    for p in p_win:
        below.append(below[-1] + p)
    return sum(p * (1 - below[wins_needed(k, alpha)]) for k, p in enumerate(p_loss))


def _simpson(f, a, b, n=200):
    """Composite Simpson's rule for f on [a, b] with even n subintervals."""
    if b <= a:
        return 0.0
    h = (b - a) / n
    total = f(a) + f(b)
    for i in range(1, n):
        total += (4 if i % 2 else 2) * f(a + i * h)
    return total * h / 3


def record_power(failures, r, delta, alpha):
    """Probability that a true relative LFR reduction `delta` becomes a significant record, when the leader
    is expected to fail `failures` times on one seed and the discordance ratio is r (delta is at most r).

    Up to EXACT_UP_TO expected leader failures F, the power comes from the exact test on both seeds.
    Above it, from a normal approximation: with r·F discordant shots, the estimated reduction on one
    seed is about N(delta, r/F). A record needs, on seed A, the McNemar z-score above z(alpha) and the estimate at least EFFECT_BAR; on seed B, the z-score above
    z(ALPHA_B); and the mean of the two estimates at least EFFECT_BAR (RULES.md, the first
    three conditions; the per-basis one, from 0.2, does not measurably change the power at the limit).

    The normal-approximation integral is evaluated in standardized coordinates u = (x - delta) / sd so
    that the grid tracks the Gaussian peak width for arbitrarily large F."""
    if failures <= EXACT_UP_TO:
        return min(1.0, exact_power(failures, r, delta, alpha) * exact_power(failures, r, delta, ALPHA_B))
    N = NormalDist()
    sd = (r / failures) ** 0.5
    za, zb = N.inv_cdf(1 - alpha), N.inv_cdf(1 - ALPHA_B)
    lo = max(za * sd, EFFECT_BAR)
    u_lo = max(-12.0, (lo - delta) / sd)
    u_hi = 12.0
    if u_hi <= u_lo:
        return 0.0

    def integrand(u):
        x = delta + sd * u
        p_b = 1.0 - N.cdf((max(zb * sd, 2.0 * EFFECT_BAR - x) - delta) / sd)
        return N.pdf(u) * p_b

    # Split at the derivative kink where zb * sd == 2 * EFFECT_BAR - (delta + sd * u).
    u_kink = (2.0 * EFFECT_BAR - zb * sd - delta) / sd
    if u_lo < u_kink < u_hi:
        total = _simpson(integrand, u_lo, u_kink, 200) + _simpson(integrand, u_kink, u_hi, 200)
    else:
        total = _simpson(integrand, u_lo, u_hi, 400)
    return min(1.0, total)  # rounding can carry either sum just past 1


def mde(failures, r, alpha):
    """Smallest true relative LFR reduction that becomes a significant record with probability POWER
    (record_power).

    At F = 5,300·r this gives about 6.3%, the figure RULES.md quotes. The relative reduction is
    (wins - losses) / F, at most the discordance ratio r, so a larger one cannot occur: None when F is
    zero or no reduction up to r reaches the power."""
    if not failures or failures <= 0:
        return None
    if record_power(failures, r, r, alpha) < POWER:
        return None
    a, b = 0.0, r
    for _ in range(50):
        m = (a + b) / 2
        a, b = (a, m) if record_power(failures, r, m, alpha) >= POWER else (m, b)
    return b


def leader_rate(board, task, regime):
    """(pooled LFR, source file) of the task's reigning record, or (None, None) when no rate is known.

    It is the record's official result. For an initial baseline the freeze run measured too, the freeze
    run's figure stands in while there is no official result and, until the suite is frozen, whenever it
    rests on more shots than that result."""
    lead, initial = leader(board, task, regime)
    if not lead:
        return None, None
    entry = board["entries"].get(lead.get("id"))
    result = task_result(entry, task) if entry else None
    pooled = ((result or {}).get("claimant") or {}).get("pooled")
    base = draft_baseline(board, task) if initial else None
    if base and base[0] == method_name(lead.get("id")):
        more_shots = board["status"] != "frozen" and pooled and (freeze_shots(board, task) or 0) > pooled["shots"]
        if not pooled or more_shots:
            return base[1], "freeze/main_run.json"
    return (pooled["lfr"], f"board/results/{lead['id']}.json") if pooled else (None, None)


def expected_failures(board, task, regime="general"):
    """The failures expected of the regime's reigning record on one seed of a claim, which pools every shard
    of the task in each of its bases; or None when the budget or the record's rate is unknown."""
    shots, _ = task_budget(board, task)
    lfr, _ = leader_rate(board, task, regime)
    return len(board["tasks"][task]["bases"]) * shots * board["suite"].get("shards", 1) * lfr if shots and lfr else None


def limits(board, task, regime="general"):
    """The detection limit at each ratio of DISCORDANCE against the regime's reigning record, each None
    where no improvement is detectable; or None when the budget or the record's rate is unknown."""
    failures = expected_failures(board, task, regime)
    return tuple(mde(failures, r, alpha_a(board, task)) for r in DISCORDANCE) if failures else None
