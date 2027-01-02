"""What the board explains in pictures and definitions: how a shot is scored, the significance rule and the glossary.

The icons are inline SVG and the rest is HTML, so the text wraps on a narrow screen and a screen reader reads it in
order. Every number comes from the suite, evaluator/ or site_limits.py, so the text follows the suite version in force.
Presentation only: a result's marks are read from its envelope, and no verdict is made here.
"""

import html
import re

from site_data import categories, record_rule
from site_limits import POWER, rule_in_force

MARKS = {True: ("yes", "&#10003;", "passed"), False: ("no", "&#10007;", "failed"), None: ("none", "&ndash;", "not judged")}


def check_mark(passed):
    """A tick, a cross, or a dash for None. The words beside it say the same, so a screen reader skips it."""
    cls, sign, _ = MARKS[passed]
    return f"<span class='mk {cls}' aria-hidden=true>{sign}</span>"


# --- How one shot is scored ---------------------------------------------------------------------------------------

def _icon(shapes):
    return f"<svg class=icon viewBox='0 0 64 40' aria-hidden=true>{shapes}</svg>"


def _bits(text, y):
    return "".join(f"<text x={x} y={y} text-anchor=middle{' class=hot' if b == '1' else ''}>{b}</text>"
                   for x, b in zip((14, 32, 50), text))


_DOTS = "".join(f"<circle cx={x} cy={y} r=4{' class=on' if (x, y) in ((25, 8), (39, 20)) else ''} />"
                for y in (8, 20, 32) for x in (11, 25, 39, 53))

PRIMER = (
    ("Noisy circuit", "A memory experiment on one code, with errors drawn at random. One run of it is a shot.",
     "<path d='M4,11 H60 M4,29 H60' /><rect x=12 y=4 width=14 height=14 rx=2 /><rect x=38 y=22 width=14 height=14 rx=2 />"
     "<path class=err d='M40,6 l9,10 M49,6 l-9,10' />"),
    ("Detection events", "The parity checks whose outcome changed from one round to the next.", _DOTS),
    ("Decoder", "The submission. It reads the events and a model of the errors, and nothing else.",
     "<rect x=6 y=3 width=52 height=34 rx=6 /><path d='M18,27 L28,13 L38,27 L48,13' /><circle class=on cx=18 cy=27 r=3.5 />"
     "<circle class=on cx=28 cy=13 r=3.5 /><circle class=on cx=38 cy=27 r=3.5 /><circle class=on cx=48 cy=13 r=3.5 />"),
    ("Predicted flips", "For each logical observable, whether the errors flipped it.", _bits("010", 26)),
    ("Compare with truth", "Only the evaluator knows which observables really flipped.",
     _bits("010", 15) + _bits("011", 36) + "<rect class=err x=42 y=2 width=16 height=36 rx=3 />"),
    ("Pass or fail", "One wrong prediction fails the whole shot.",
     "<path class=ok d='M8,21 l7,8 l12,-17' /><path class=err d='M39,12 l15,17 M54,12 l-15,17' />"),
    ("Block LFR", "The failed shots divided by all shots, over both memory bases. Lower is better.",
     "<text x=32 y=15 text-anchor=middle>failed</text><path d='M8,21 H56' /><text x=32 y=35 text-anchor=middle>shots</text>"),
)


def primer(terms):
    """How one shot is decoded and scored, in seven steps."""
    items = "".join(f"<li>{_icon(shapes)}<div><b>{name}</b><p>{terms.link(text)}</p></div></li>"
                    for name, text, shapes in PRIMER)
    return ("<section class=primer><h2 id=how-it-works>How a decoder is scored</h2>"
            f"<ol class='flow seven' role=list>{items}</ol></section>")


# --- The significance rule ----------------------------------------------------------------------------------------

def family_text(tasks):
    """The size of a claim's Holm-Bonferroni family, from the ranked names of the suite."""
    sizes = {c: len(names) for c, names in categories.families(tasks).items()}
    if len(sizes) == 1:
        return f"the {next(iter(sizes.values()))} ranked tasks"
    return "the ranked tasks of its time category (" + ", ".join(f"{n} within {c} time" for c, n in sizes.items()) + ")"


def rule_steps(over, rule):
    """The conditions of a significant record under ``rule`` (evaluator/record_rule.py), as (name, text) pairs.
    ``over`` names the family of tests."""
    steps = [("Wins on seed A", f"A paired test on fresh shots rejects at a family-wise &alpha; = {rule.family_alpha:g}, shared by Holm&ndash;Bonferroni over {over}."),
             (f"Cuts the LFR by {rule.bar:.0%} or more", "On seed A alone, and on seeds A and B pooled." if rule.bar_on_seed_a
              else "On seeds A and B pooled."),
             ("Replicates on seed B", f"The same paired test on a second set of fresh shots rejects at &alpha; = {rule.replication_alpha:g}.")]
    if rule.basis_margin is not None:
        steps.append(("Holds in each basis", f"On both seeds pooled, it fails at most {rule.basis_margin:.0%} more often than the "
                                             "reigning record in the X basis, and in the Z basis."))
    return steps


def rule_flow(steps, terms, end, marks=None, passed=None, why=""):
    """The rule as a row of steps that ends in ``end``. ``marks``, one (passed or None, detail) per step, and
    ``passed``, the verdict, show how a result did, and ``why`` gives a reason that is none of the steps."""
    items = []
    for i, (name, text) in enumerate(steps):
        mark = ""
        if marks:
            ok, detail = marks[i]
            mark = f"<p class=outcome>{check_mark(ok)} <b>{MARKS[ok][2]}</b>{': ' + detail if detail else ''}</p>"
        items.append(f"<li><div><span class=n aria-hidden=true>{i + 1}</span> <b>{name}</b><p>{terms.link(text)}</p>{mark}</div></li>")
    cls = "end" if passed is None else "end yes" if passed else "end no"
    items.append(f"<li class='{cls}'><div>{'' if passed is None else check_mark(passed) + ' '}<b>{end}</b>{f'<p>{why}</p>' if why else ''}</div></li>")
    return f"<ol class='flow rule' role=list>{''.join(items)}</ol>"


def _pct(x):
    return "-" if x is None else f"{x:.1%}"


def claim_marks(row, v, steps, rule):
    """How a claim did on each of ``steps``, which are ``rule``'s: (True, False or None where it was not judged, detail).

    ``row`` is the task's seed-A row of the envelope and ``v`` its verdict (evaluate.py, stage_a_rows and seed_b)."""
    tested = "wins" in row  # otherwise no paired test ran: a DNF, a time over the limit or an early stop
    first = (bool(row.get("holm_rejects")) if tested else None,
             f"{row['wins']:,} wins, {row['losses']:,} losses, p = {row['p']:.2g}" if tested else "")
    cut, both = row.get("reduction"), v.get("reduction_pooled")
    detail = f"{_pct(cut)} on seed A" + (f", {_pct(both)} on both" if both is not None else "") if tested else ""
    if not tested:
        second = None
    elif cut is None or (rule.bar_on_seed_a and cut < rule.bar):
        second = False
    else:
        second = None if both is None else both >= rule.bar  # undecided without seed B
    p_b = v.get("p_seed_b")
    marks = [first, (second, detail), (None, "") if p_b is None else (p_b <= rule.replication_alpha, f"p = {p_b:.2g}")]
    if len(steps) > 3:
        pb = v.get("per_basis")
        marks.append((None, "") if not pb else (bool(pb["met"]), ", ".join(
            f"{html.escape(str(b))} {_pct(x['reduction'])}" for b, x in sorted(pb["bases"].items())) + " reduction"))
    return marks


def claim_flow(env, task, terms):
    """The rule's steps with this result's marks, or "" when it claimed no record on the task."""
    row = (env.get("stage_a") or {}).get(task) or {}
    v = (env.get("verdicts") or {}).get(task) or {}
    if not row.get("claimed") or not v:
        return ""
    names = [n for n in env.get("family") or [] if categories.category_of(n) == categories.category_of(task)]
    over = f"{len(names)} ranked tasks" if names else "the ranked tasks"
    rule = record_rule.recorded(env)
    if rule.basis_margin is None:  # the verdict names it too
        rule = rule._replace(basis_margin=(v.get("per_basis") or {}).get("margin"))
    steps = rule_steps(over, rule)
    won = bool(v.get("significant_record"))
    marks = claim_marks(row, v, steps, rule)
    # A claim can also end without failing a step: a DNF, the time limit, a validity check or an early stop.
    why = "" if won or any(ok is False for ok, _ in marks) else html.escape(str(v.get("reason") or v.get("note") or ""))
    return rule_flow(steps, terms, "Significant record" if won else "Not a significant record", marks, won, why)


def small_cuts(rule):
    """What the effect-size bar means for a decoder whose true reduction is exactly the bar."""
    bar = f"{rule.bar:.0%}"
    if rule.bar_on_seed_a:
        return (f"Because seed A requires an observed cut of at least {bar} (and seeds A and B pooled also {bar}), a decoder "
                f"whose true reduction is exactly {bar} succeeds at most 37.5% of the time, at any budget.")
    return (f"Because the cut observed on seeds A and B pooled must be at least {bar}, a decoder whose true reduction is "
            f"exactly {bar} succeeds at most half of the time, at any budget. On most tasks the budget is the tighter "
            "limit, and improvements of a few percent are not reliably detected.")


# --- The glossary -------------------------------------------------------------------------------------------------

def glossary(board):
    """The terms of the board: (id, name, one-sentence definition, more). The sentence is also the term's tooltip, so
    it is plain text; ``more`` is HTML."""
    suite = board["suite"]
    ten = categories.CATEGORIES[categories.DEFAULT]["multiplier"]
    out = [
        ("code", "[[n,k,d]]", "A quantum error-correcting code with n physical qubits, k logical qubits and distance d.",
         "The distance is the smallest number of single-qubit errors that can change a logical qubit unnoticed. [[72,12,6]] "
         "stores 12 logical qubits in 72 physical ones."),
        ("shot", "Shot", "One run of the noisy circuit, decoded once.", "A shot fails when the decoder predicts any logical "
         "observable wrongly."),
        ("lfr", "Block LFR", "The block logical failure rate: the fraction of shots in which any logical observable is "
         "predicted wrongly.", "It is pooled over the X and Z memory bases, and it is the only ranked number. Lower is better."),
        ("basis", "Basis", "Whether the memory experiment protects the logical X or the logical Z operators.",
         "Every task runs in both, with the same number of shots in each." if all(len(t["bases"]) > 1 for t in board["tasks"].values())
         else "A task runs in both, with the same number of shots in each, unless its page says it has one."),
        ("shard", "Shard", "One of the independent jobs that share the shots of a task.",
         f"A claimed task is decoded in {suite.get('shards', 1)} shards on each of seeds A and B, each with fresh shots, and a seed's counts are pooled."),
        ("regime", "Regime", "Whether a decoder is general, or was tuned or trained on these tasks (instance-specific).",
         "A general decoder works from the detector error model alone. The two regimes have separate records. "
         "<a href='faq.html#regimes'>More in the FAQ</a>."),
        ("reigning-record", "Reigning record", "The decoder a new claim on a task has to beat.",
         "It starts as the best pinned baseline. A valid entry with a lower LFR does not replace it: only a significant "
         "record does." + (" If the maintainers pin a stronger baseline while a baseline still holds the record, that one "
                           "takes it over." if categories.in_force(suite["version"]) else "")),
        ("significant-record", "Significant record", "A valid entry that passed every step of the significance rule against "
         "the reigning record.", "<a href='rules.html#significant-record'>The rule, step by step</a>."),
        ("seed", "Seed A and seed B", "Two independent sets of fresh shots: the first tests a claim, and the second "
         "repeats the test.", "A claim reaches seed B only if it passes seed A."),
        ("paired-test", "Paired test", "A comparison of two decoders on the same shots, which counts only the shots that "
         "exactly one of them gets right.", "The board uses the exact one-sided McNemar test. A win is a shot the reigning "
         "record fails and the claimant gets right, and a loss is the reverse."),
        ("holm", "Holm–Bonferroni", "A correction that makes a test stricter when several tasks are tested together, so "
         "that luck on one of them does not make a record.",
         f"The chance of any false rejection on seed A stays at most {rule_in_force(board).family_alpha:g} over {family_text(board['tasks'])}."),
        ("mde", "Minimum detectable effect (MDE)", "The smallest true cut in LFR that becomes a significant record with "
         f"{POWER:.0%} probability.", "The task pages call it the smallest detectable improvement. It is for information "
         "only. <a href='faq.html#minimum-detectable-effect'>More in the FAQ</a>."),
        ("epsilon-r", "ε_r", "The logical failure rate per round of the circuit, derived from the block LFR.",
         "&epsilon;<sub>r</sub> = 1 &minus; (1 &minus; P<sub>B</sub>)<sup>1/R</sup>, for a block LFR of P<sub>B</sub> over R "
         "rounds. It assumes independent rounds. Reported, never ranked."),
        ("q", "Q (memory quop proxy)", "A custom unranked heuristic: Q = k / ε_r, where k is the number of logical qubits "
         "and ε_r is the per-round block failure rate.",
         "Because Q multiplies by k, a k = 12 code gets 12× higher Q than a k = 1 code at the same per-round block failure "
         "rate. It assumes independent rounds and is not a direct count of fault-tolerant logical operations or MegaQuOp "
         "progress. Reported, never ranked."),
        ("evidence-level", "Evidence level", "A summary chip describing how much evaluator checking a valid result cleared.",
         "<code>statistically validated</code> means valid on the full declared shot budget and does <b>not</b> mean the "
         "entry beat the reigning record. <code>reproduced</code> marks a significant record. Invalid or DNF tasks show "
         "no level. <a href='rules.html#evidence-levels'>All four levels</a>."),
        ("dnf", "DNF", "Did not finish: the decoder did not decode every shot within the time cap.",
         "No partial run is scored. <a href='faq.html#dnf'>More in the FAQ</a>."),
    ]
    if categories.in_force(suite["version"]):
        out.append(("time-category", "Time category", f"A limit on decoding time with records of its own: {ten} times, or "
                    "one time, what serial BP+LSD-0 needs for the same shots.",
                    "<a href='rules.html#time-categories'>The two categories</a>."))
    return out


# Where the board's own text uses a term, as (pattern, glossary id). "basis" and "shot" are matched as whole words.
PATTERNS = (
    (r"\[\[n,k,d\]\]", "code"), (r"[Bb]lock LFR", "lfr"), (r"[Bb]lock logical failure rate(?: \(LFR\))?", "lfr"), (r"\bLFR\b", "lfr"),
    (r"\b[Ss]hots?\b", "shot"), (r"\bmemory bas[ei]s\b", "basis"), (r"\b[XZ] basis\b", "basis"), (r"\b[Ss]hards?\b", "shard"),
    (r"\bregimes?\b", "regime"), (r"\b[Pp]aired (?:exact )?test\b", "paired-test"), (r"\bHolm&ndash;Bonferroni\b", "holm"),
    (r"\b[Mm]inimum detectable effect\b", "mde"), (r"\bMegaQuOp\b", "q"), (r"\bmemory quop proxy\b", "q"),
    (r"\bper-round failure rate\b", "epsilon-r"), (r"\bfailure rate per round\b", "epsilon-r"), (r"\bDNF\b", "dnf"),
    (r"\bDid not finish\b", "dnf"), (r"\breigning record\b", "reigning-record"), (r"\btime categor(?:y|ies)\b", "time-category"),
)
_ANY = re.compile("|".join(f"(?P<t{i}>{p})" for i, (p, _) in enumerate(PATTERNS)))
_SKIP = ("a", "abbr", "code", "svg", "summary", "dt", "h1", "h2", "h3", "h4")


class Terms:
    """Links the first use of each glossary term on one page, with its definition as a tooltip.

    Only text between tags changes, and only by wrapping it, so well-formed escaped HTML stays so. It is meant for
    text this site wrote: a page passes its own paragraphs, never a submission's."""

    def __init__(self, board, rel=""):
        self.rel, self.seen = rel, set()
        self.tips = {i: tip for i, _, tip, _ in glossary(board)}

    def _wrap(self, m):
        key = PATTERNS[int(m.lastgroup[1:])][1]
        if key in self.seen or key not in self.tips:
            return m.group(0)
        self.seen.add(key)
        return (f"<a class=term href='{self.rel}glossary.html#{key}'><abbr title='{html.escape(self.tips[key], quote=True)}'>"
                f"{m.group(0)}</abbr></a>")

    def link(self, text):
        out, inside = [], []
        for part in re.split(r"(<[^>]+>)", text):
            tag = re.match(r"<(/?)([a-z][a-z0-9]*)", part)
            if tag:
                if tag[2] in _SKIP:
                    if not tag[1]:
                        inside.append(tag[2])
                    elif inside:
                        inside.pop()
            elif not inside:
                part = _ANY.sub(self._wrap, part)
            out.append(part)
        return "".join(out)
