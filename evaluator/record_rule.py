"""The parameters of the significance rule, per suite version (RULES.md, "Significant records").

The one place that holds them: the evaluator, the board, cli/decoder.py and the freeze tools all read `of(version)`.

The version is that of the suite the official run is judged under, never a task's own. A task can keep version 0.2.0
in suite 0.3.0 (categories.task_version), and a Holm-Bonferroni family then spans tasks of both versions, so one family
needs one level. A re-score passes the suite version the envelope records (`task_version`), so a result keeps its rule.

Standard library only, as categories.py: the site build and the command line run without the pinned environment.
"""

import re
from typing import NamedTuple, Optional


class Rule(NamedTuple):
    since: tuple  # the first suite version, (major, minor), it applies to
    family_alpha: float  # seed A: the family-wise level of each Holm-Bonferroni family
    replication_alpha: float  # seed B: the level of the same paired test
    bar: float  # the least relative LFR reduction, on seeds A and B pooled
    bar_on_seed_a: bool  # whether seed A alone must reach the bar too
    basis_margin: Optional[float]  # how much worse a basis may be on both seeds pooled; None: no such condition


RULES = (
    Rule((0, 1), family_alpha=0.01, replication_alpha=0.05, bar=0.05, bar_on_seed_a=True, basis_margin=None),
    Rule((0, 2), family_alpha=0.01, replication_alpha=0.05, bar=0.05, bar_on_seed_a=True, basis_margin=0.05),
    Rule((0, 3), family_alpha=0.05, replication_alpha=0.05, bar=0.03, bar_on_seed_a=False, basis_margin=0.05),
)


def of(suite_version):
    """The rule of a suite version. A string that names no version gets the first one."""
    m = re.match(r"(\d+)\.(\d+)\.", str(suite_version))
    version = (int(m[1]), int(m[2])) if m else (0, 0)
    return next((r for r in reversed(RULES) if version >= r.since), RULES[0])


def recorded(env):
    """The rule a result envelope was judged under: its suite version's, with the parameters it records itself.

    An envelope from before 0.3 does not record `bar_on_seed_a` and `replication_alpha`."""
    own = {k: env[k] for k in ("family_alpha", "replication_alpha", "bar", "bar_on_seed_a") if k in env}
    return of(env.get("task_version"))._replace(basis_margin=env.get("basis_margin"), **own)
