"""The board's pages: home, one page per task, one per entry, rules, significant records and the attempt ledger.

The layout follows the synthesis board (unitaryfoundation/synthesis-challenge):
the same hero, navigation, task cards, board tables, fact lists and footer.
Every string that comes from a submission is escaped here, and every URL from
one goes through safe_url. Measured figures are the evaluator's; anything the
submission declares is labelled as declared or self-reported.
"""

import html
import json
import math

from site_charts import interval_scale, interval_strip, pareto_frontier, running_best_svg, time_svg
from site_data import (basis_rates, compared_entries, CODE_TEXT, REGIMES, TRACK_TITLES, TRACKS, categories, claimed_no_record, draft_baseline, early_stop,
                       evidence_level, has_categories, record_apart, record_rule, shared_record, stopped_early, in_regime, is_draft, is_record, is_valid, known_answer_gate, leader, leader_name, method_name,
                       noise_text, replaces_instance_specific, same_code, siblings, table_rows, task_budget, task_result, task_title, time_multiple,
                       valid_rows, variant_text)
from site_explain import Terms, check_mark, claim_flow, family_text, glossary, primer, rule_flow, rule_steps, small_cuts
from site_exports import bibtex, dataset_json
from site_limits import DISCORDANCE, POWER, alpha_a, expected_failures, leader_rate, limits, record_power, rule_in_force
from site_render import REPO, REPO_ROOT, SITE_URL, authors_compact, authors_html, draft_banner, head, md_to_html, \
    json_for_html, page_footer, page_hero, safe_url

MEGAQUOP = 1e6


def esc(s):
    return html.escape(str(s), quote=True)


def rate(x):
    return "-" if x is None else f"{x:.2e}"


def lfr_pct(x):
    """A block LFR as a percentage with three significant digits and at least two decimals, or '-'."""
    if x is None:
        return "-"
    if x <= 0:
        return "0%"
    return f"{100 * x:.{max(2, 2 - math.floor(math.log10(100 * x)))}f}%"


def more(summary, text):
    """Detail a reader can open, in one paragraph."""
    return f"<details class=more><summary>{summary}</summary><p>{text}</p></details>"


def run_href(url):
    """The attribute-escaped official-run URL, or None when it is missing or not HTTP(S)."""
    if not isinstance(url, str):
        return None
    try:
        return safe_url(url, allow_relative=False)
    except ValueError:
        return None


def run_link(url, text="run"):
    href = run_href(url)
    return f"<a href='{href}'>{text}</a>" if href else "-"


def board_table(cols, rows, label, toggle=None, ver_toggle=None, row_classes=None):
    """A board table in its horizontal-scroll wrapper, which ``label`` names for a screen reader and which
    takes keyboard focus, so that a table wider than the page can be scrolled without a mouse.

    ``cols`` is a list of (header HTML, plain-text label, class); every cell
    carries its column's label as ``data-label`` for the narrow-screen card
    layout. ``rows`` is a list of cell-HTML lists; a plain string in it is a
    divider, one cell across the whole table. With ``toggle``, an id for the page, the columns whose class
    has "sec" are hidden until the checkbox above the table is ticked. With ``ver_toggle``, rows marked
    "oldver" in ``row_classes`` are hidden until checked. The stylesheet does it, with no script.
    """
    cols = [(h, lab, f"'{c}'" if " " in c else c) for h, lab, c in cols]
    head_cells = "".join(f"<th{f' class={c}' if c else ''}>{h}</th>" for h, _, c in cols)
    classes = row_classes if row_classes is not None else [""] * len(rows)
    body = "".join(f"<tr class=divider><td colspan={len(cols)}><div>{row}</div></td></tr>" if isinstance(row, str) else
                   f"<tr{f' class={cls}' if cls else ''}>" + "".join(
                       f"<td data-label='{esc(lab)}'{f' class={c}' if c else ''}>{cell}</td>"
                       for (_, lab, c), cell in zip(cols, row)) + "</tr>"
                   for row, cls in zip(rows, classes))
    box = ""
    if toggle:
        names = ", ".join(h.replace("<br>", " ") for h, _, c in cols if "sec" in c)
        box += (f"<input type=checkbox class=coltoggle id={toggle}><label for={toggle}>Show more columns "
                f"<span class=note>({names})</span></label>")
    if ver_toggle:
        box += (f"<input type=checkbox class=vertoggle id={ver_toggle}><label for={ver_toggle}>"
                "Also show results from earlier versions <span class=note>(unpaired across versions)</span></label>")
    table = (f"{box}<div class=boardwrap tabindex=0 role=region aria-label='{esc(label)}'><table class=board><thead><tr>{head_cells}</tr></thead>"
             f"<tbody>{body}</tbody></table></div>")
    return f"<div class=tablescope>{table}</div>" if box else table


def q_cell(q):
    """Derived memory quop proxy Q = k / ε_r (reported heuristic, not ranked)."""
    if q is None:
        return "-"
    return f"<span title='Quop proxy Q = k / &epsilon;r (assumes independent rounds; scales linearly with k logical qubits)'>{q:,.0f}</span>"


def code_name(code):
    n, k, d = code.split("-")
    return f"[[{n},{k},{d}]]"


def code_link(t):
    """The code's name, linked to its page on the QEC Challenge when its circuits come from there."""
    name = code_name(t["code"])
    if not t.get("on_qec_challenge"):
        return name
    return f"<a href='https://qecchallenge.com/codes/{esc(t['code'])}.html'>{name}</a> on the QEC Challenge"


def about_task(t):
    """The task's code in words, then what sets it apart from a task with the ranked noise."""
    return f"{CODE_TEXT.get(t['code'], '')} {variant_text(t)}".strip()


def rounds_text(t):
    """The task's rounds and bases on its card: '6 rounds, X and Z memory', or a gate's rounds on each side."""
    bases = " and ".join(sorted(t["bases"]))
    if t.get("gate_rounds"):
        before, after = t["gate_rounds"]
        return f"{before} rounds before the gate and {after} after, {bases} bas{'es' if len(t['bases']) > 1 else 'is only'}"
    return f"{esc(t['code'].split('-')[2])} rounds, {bases} memory{'' if len(t['bases']) > 1 else ' only'}"


def task_href(task, rel=""):
    return f"{rel}tasks/{esc(task)}.html"


def entry_href(sid, rel=""):
    return f"{rel}entries/{esc(sid)}.html"


def regime_label(regime):
    return regime.replace("_", "-")


def _shell(title, path, lead, status, rel, description=None, crumbs=()):
    """The page's head, banner and hero. ``crumbs`` are the (name, link) pages between the board and this one."""
    trail = () if path == "" else (("Board", f"{rel}index.html"), *crumbs, (title, None))
    return [head(f"{title} | Decoder Challenge" if title != "Decoder Challenge" else title, rel=rel,
                 path=path, description=description), draft_banner(status), page_hero(esc(title), lead, rel, "index.html" if path == "" else path, trail)]


def _close(rel=""):
    return "</main>" + page_footer(rel) + "</body></html>"


def attempts_of(e, task):
    return (e.get("attempts") or {}).get(task, 0)


def row_version(e, task):
    """The task version under which ``e`` was evaluated on ``task``, or None."""
    per = (e.get("envelope") or {}).get("task_versions") or {}
    return per.get(task) or e.get("task_version")


def chips(e, task):
    out = []
    if e.get("baseline"):
        out.append("<span class='lvl baseline'>baseline</span>")
    if is_draft(e, task):
        out.append("<span class='lvl draft'>draft</span>")
    ver = row_version(e, task)
    if ver:
        out.append(f"<span class='lvl version' title='Task version'>{esc(ver)}</span>")
    if is_record(e, task):
        n = attempts_of(e, task)
        out.append(f"<span class='lvl significant_record'>significant record</span> "
                   f"<span class=adv>{n} attempt{'s' if n != 1 else ''}</span>")
    elif is_valid(e, task):
        out.append("<span class='lvl valid'>valid</span>")
        if stopped_early(e["envelope"], task):
            out.append("<span class=note>claim stopped early</span>")
        if says_unclaimed(e, task):
            out.append("<span class=note>no record claimed</span>")
    else:
        out.append("<span class='lvl invalid'>invalid</span>")
    out.append(evidence_chip(e, task))
    return " ".join(x for x in out if x)


_EVIDENCE_TIPS = {
    "structurally_valid": "Output shape, empty syndrome, smoke check and determinism passed.",
    "correctness_checked": "Passed structural and single-fault correctness checks.",
    "statistically_validated": "Valid on the full declared shot budget (does not mean it beat the reigning record).",
    "reproduced": "Significant record: cleared seed A, effect-size bar and seed-B replication.",
}


def evidence_chip(e, task):
    """The result's evidence level (RULES.md), or nothing when it has none."""
    lvl = evidence_level(e, task)
    if not lvl:
        return ""
    tip = _EVIDENCE_TIPS.get(lvl, "Evidence level, defined in RULES.md.")
    return (f"<span class='lvl evidence' title='{esc(tip)}'>"
            f"{esc(lvl.replace('_', ' '))}</span>")


def interval(pooled):
    if pooled["failures"] == 0:
        return f"&le; {lfr_pct(pooled.get('cp_upper95'))}"
    lo, hi = pooled["wilson95"]
    return f"{lfr_pct(lo)} &ndash; {lfr_pct(hi)}"


def per_basis(result):
    return "<br>".join(f"<span class=basis>{b} {lfr_pct(po['lfr'])} ({interval(po)})</span>"
                       for b, po in basis_rates(result).items())


BOARD_COLS = [("Entry", "Entry", ""), ("Level", "Level", ""), ("Block LFR<br>95% interval", "Block LFR, 95% interval", "num"),
              ("Interval, drawn", "Interval, drawn", "strips"),
              ("Failures / shots", "Failures / shots", "num"),
              ("Per basis", "Per basis", "sec"), ("&epsilon;<sub>r</sub>", "\u03b5_r", "num sec"), ("Quop proxy<br>(k/&epsilon;<sub>r</sub>)", "Quop proxy (k/\u03b5_r)", "num sec"),
              ("Time", "Time", "num"), ("Peak MB", "Peak MB", "num sec"), ("Authors", "Authors", "")]


def times(x):
    """A multiple of serial BP+LSD-0's time: 2.01x, 0.0095x."""
    return (f"{x:,.2f}" if x >= 0.1 else f"{x:.2g}") + "&times;"


def time_cell(result):
    """The decoding time as a multiple of serial BP+LSD-0 from the same job, over the job's own seconds."""
    wall, mult = result["claimant"].get("wall_seconds"), time_multiple(result)
    seconds = "-" if wall is None else f"{wall:,.0f} s" + (" <wbr>(one shard)" if result["claimant"].get("shards") else "")
    return seconds if mult is None else f"{times(mult)}<br><span class=note>{seconds}</span>"


def drawn_interval(pooled):
    """The (low, high) rates of an entry's 95% interval as the board states it: from 0 when it had no failure."""
    if pooled["failures"] == 0:
        return 0.0, pooled.get("cp_upper95") or 0.0
    return tuple(pooled["wilson95"])


def strip_cell(pooled, record, scale):
    """The drawn 95% interval of one row. ``record`` is the reigning record's pooled counts, or None."""
    if not scale:
        return "-"
    own, band = drawn_interval(pooled), drawn_interval(record) if record else None
    label = f"95% interval {html.unescape(interval(pooled))}"
    if band and record is not pooled:
        apart = "below" if own[1] < band[0] else "above" if own[0] > band[1] else "overlaps"
        label += f", {apart} the reigning record's"
    return interval_strip(pooled["lfr"], own, band, scale, label)


STRIP_KEY = (
    ("<svg class=strip aria-hidden=true><line class=ci x1=0 y1=50% x2=100% y2=50% /><circle class=pt cx=50% cy=50% r=3.5 /></svg>",
     "an entry's LFR and 95% interval"),
    ("<svg class=strip aria-hidden=true><rect class=band x=0 y=0 width=100% height=100% /></svg>",
     "the reigning record's interval"),
)


def strip_note(has_record):
    """The key under a table with drawn intervals."""
    return ("<div class='note stripnote'>" + chart_key(STRIP_KEY if has_record else STRIP_KEY[:1], "'chartkey stripkey'")
            + more("How to read the intervals", "The drawn intervals of one table share a logarithmic scale. The LFR of an entry "
                   "is an estimate from its own shots, and fewer shots give a wider interval. "
                   + ("So a dot to the left of the band is not yet a win, least of all where its interval overlaps the "
                      "band: another set of shots could put it on the other side. " if has_record else
                      "The reigning record's interval is drawn behind the rows once it has a valid official result here. ")
                   + "The drawing decides nothing. Only the paired test on the same shots does.")
            + "</div>")


def entry_row(e, result, task, rel="", record=None, scale=None):
    cl = result["claimant"]
    po = cl["pooled"]
    d = result.get("derived") or {}
    mem = "-" if not cl.get("peak_memory_bytes") else f"{cl['peak_memory_bytes'] / 2**20:,.0f}"
    shards = cl.get("shards")
    shard_note = f"<br><span class=note>{len(shards)} shard{'s' if len(shards) != 1 else ''}</span>" if shards else ""
    return [f"<a href='{entry_href(e['submission_id'], rel)}'>{esc(e['submission_id'])}</a>",
            chips(e, task), f"{lfr_pct(po['lfr'])}<br><span class=note>{interval(po)}</span>",
            strip_cell(po, record, scale), f"{po['failures']:,} / <wbr>{po['shots']:,}{shard_note}",
            per_basis(result), rate(d.get("per_round_failure_rate")), q_cell(d.get("memory_quop_proxy")),
            time_cell(result), mem, authors_compact([str(a) for a in e.get("authors", [])])]


UNRANKED = ("<b>Not ranked.</b> The LFRs below are point estimates, each from the entry's own fresh shots. They are "
            "listed from low to high, and that order is not a ranking.")
UNCLAIMED = (" An entry marked &ldquo;no record claimed&rdquo; was not put to the paired test against the reigning "
             "record.")


APART = (" In runs from v0.2, the reigning record is not decoded on such an entry's shots, so the two rates come from "
         "different shots.")


def says_unclaimed(e, task):
    """Whether the board marks a valid entry as having claimed no record. Pinned baselines never claim one."""
    return not e.get("baseline") and not is_record(e, task) and claimed_no_record(e, task)


def freeze_rate(board, task, regime, linked=True):
    """The reigning record's rate from the freeze runs, in words, while the suite is frozen and the record
    has no official result; otherwise "". Before the freeze, the draft figures show it."""
    lfr, source = leader_rate(board, task, regime)
    if board["status"] != "frozen" or source != "freeze/main_run.json":
        return ""
    return f"LFR {100 * lfr:.3g}% in the {freeze_run(board, task, linked)}"  # the file rounds the rate


def freeze_run(board, task, linked=True):
    """The freeze run behind the task's rate in freeze/main_run.json, by name, linked when its id is known."""
    main = board.get("main_run") or {}
    # A baseline the confirm stage pinned after the main run names its own run and stage.
    rec = main["best_baseline"][task]
    run, stage = rec.get("run", main.get("run")), esc(rec.get("stage", "main freeze run"))
    if not linked or not isinstance(run, int) or isinstance(run, bool):
        return stage
    return f"<a href='{REPO_ROOT}/actions/runs/{run}'>{stage}</a>"


def leader_line(board, task, regime, rel=""):
    lead, initial = leader(board, task, regime)
    if not lead:
        return "<p class=leader>No reigning record.</p>"
    name = esc(leader_name(lead))
    e = board["entries"].get(lead["id"])
    if e:
        name = f"<a href='{entry_href(lead['id'], rel)}'>{name}</a>"
    cross = bool(not initial and e and e["training_regime"] != regime)
    pending = not (e and is_valid(e, task))
    stand_in = freeze_rate(board, task, regime)
    best_pinned = ""
    if initial:
        best_pinned = " &middot; the best pinned baseline" + (
            "" if board["status"] == "frozen" else ", provisional until freeze")
    return (f"<p class=leader>Reigning record: <b>{name}</b>"
            f"{best_pinned}"
            f"{' &middot; a <code>general</code> record that also beat the instance-specific leader' if cross else ''}"
            f"{' &middot; no valid official result on the board yet' if pending else ''}"
            f"{' &middot; ' + stand_in if stand_in else ''}"
            "</p>")


def regime_tables(board, task, rel=""):
    P = []
    current_ver = board["tasks"][task]["version"].split("-")[0]
    for regime in REGIMES:
        records, unranked = table_rows(board, task, regime)
        P.append(f"<div class=regime>{regime_label(regime)}</div>")
        lead = leader(board, task, regime)[0]
        if regime == "instance_specific" and lead and not (records or unranked) \
                and lead.get("id") == (leader(board, task, "general")[0] or {}).get("id"):
            P.append("<p class=note>No instance-specific entries yet. The reigning record is the same as for general "
                     f"entries: {esc(leader_name(lead))}.</p>")
            continue
        P.append(leader_line(board, task, regime, rel))
        if records or unranked:
            held = board["entries"].get((lead or {}).get("id"))
            record = task_result(held, task)["claimant"]["pooled"] if held and is_valid(held, task) else None
            pools = [r["claimant"]["pooled"] for _, r in records + unranked]
            scale = interval_scale([drawn_interval(po) for po in pools + ([record] if record else [])])
            rec_rows = [entry_row(e, r, task, rel, record, scale) for e, r in records]
            unr_rows = [entry_row(e, r, task, rel, record, scale) for e, r in unranked]
            rec_cls = ["" for _ in records]
            unr_cls = ["oldver" if (v := row_version(e, task)) and v != current_ver else "" for e, _ in unranked]
            has_old = any(unr_cls)
            unclaimed = [e for e, _ in unranked if says_unclaimed(e, task)]
            divider = (UNRANKED + (UNCLAIMED if unclaimed else "")
                       + (APART if any(record_apart(board, e, task) for e in unclaimed) else ""))
            all_rows = rec_rows + ([divider] if unranked else []) + unr_rows
            all_cls = rec_cls + ([""] if unranked else []) + unr_cls
            reg_id = regime_label(regime)
            P.append(board_table(BOARD_COLS, all_rows, f"{reg_id.capitalize()} entries",
                                 toggle=f"more-columns-{reg_id}",
                                 ver_toggle=f"earlier-versions-{reg_id}" if has_old else None,
                                 row_classes=all_cls))
            P.append(strip_note(record is not None))
        else:
            P.append("<p class=note>No valid entries yet.</p>")
        P.append(progress_chart(board, task, regime))
    return "".join(P)


def _pooled_lfr(e, task):
    return (((task_result(e, task) or {}).get("claimant") or {}).get("pooled") or {}).get("lfr")


def progress_points(board, task, regime):
    """The chart's data: (points, baselines, start) for one task and regime.

    Points are the valid non-baseline entries of the regime, in the order their results reached main:
    (id, pooled LFR, significant record, draft). Baselines are every valid pinned baseline on the task,
    whatever its regime, as (method name, pooled LFR). Start is the pooled LFR of the initial reigning
    record, the one the regime began with, or None. The freeze run's best baseline is added when it is the
    initial reigning record and has no valid result on the board, and its rate is then the start. Until the
    suite is frozen it is marked as a draft, and also added when no baseline is on the board.
    """
    points, baselines, start = [], [], None
    initial = (board["leaders"].get(f"{task}|initial") or {}).get("id")
    for sid in board["order"]:
        e = board["entries"][sid]
        if not is_valid(e, task):
            continue
        lfr = _pooled_lfr(e, task)
        if sid == initial:
            start = lfr
        if e.get("baseline"):
            baselines.append((method_name(sid) or sid, lfr))
        elif in_regime(e, task, regime):
            points.append((sid, lfr, is_record(e, task), is_draft(e, task)))
    base, frozen = draft_baseline(board, task), board["status"] == "frozen"
    if base:
        stands_in = start is None and base[0] == method_name(initial)
        if stands_in:
            start = base[1]
        if stands_in or not (baselines or frozen):
            baselines.append((f"{base[0]} ({'freeze run' if frozen else 'draft'})", base[1]))
    return points, baselines, start


def _key_mark(shape):
    return f"<svg class='chart mark' viewBox='0 0 22 14' aria-hidden=true>{shape}</svg>"


KEY_LINE = (_key_mark("<path class=run d='M0,7 L22,7' />"), "reigning record")
KEY_RECORD = (_key_mark("<circle class='pt sig' cx=11 cy=7 r=6 />"), "significant record")
KEY_ENTRY = (_key_mark("<circle class=pt cx=11 cy=7 r=4 />"), "entry")
KEY_BASELINE = (_key_mark("<line class=base x1=0 y1=7 x2=22 y2=7 />"), "pinned baseline")
KEY_FRONT = (_key_mark("<path class=front d='M0,2 H11 V12 H22' />"), "Pareto frontier")
KEY_KINDS = {"baseline": (_key_mark("<circle class='pt baseline' cx=11 cy=7 r=4.5 />"), "pinned baseline"),
             "general": (_key_mark("<circle class='pt general' cx=11 cy=7 r=4.5 />"), "general entry"),
             "instance_specific": (_key_mark("<circle class='pt instance_specific' cx=11 cy=7 r=4.5 />"),
                                   "instance-specific entry")}


def chart_key(items, cls="chartkey"):
    """A chart's legend, from (mark, name) pairs."""
    return f"<ul class={cls}>" + "".join(f"<li>{mark}{name}</li>" for mark, name in items) + "</ul>"


def progress_chart(board, task, regime):
    """The record chart of one task and regime, with its caption, or "" before any entry is valid."""
    points, baselines, start = progress_points(board, task, regime)
    first = "initial reigning record" if start is not None else "first significant record"
    svg = running_best_svg(points, baselines, f"Reigning record pooled LFR on {task}, {regime}, after each "
                                              f"result: it starts at the {first} and moves only "
                                              "at a significant record that is not a draft; each entry's own "
                                              "LFR is a dot", start)
    if not svg:
        return ""
    initial = esc(leader_name(board["leaders"].get(f"{task}|initial")) or "none")
    begins = (f"starts at the initial reigning record, {initial}," if start is not None else
              f"starts at the first significant record, because the initial one, {initial}, has no valid result "
              "on the board,")
    moved = any(sig and not draft for _, _, sig, draft in points)
    key = chart_key(([KEY_LINE] if start is not None or moved else []) + ([KEY_RECORD] if moved else [])
                    + [KEY_ENTRY] + ([KEY_BASELINE] if baselines else []))
    return ("<figure class=progress>" + svg + f"<figcaption class=note>{key}The solid line {begins} and moves only at "
            "a significant record that is not a draft. A dot below the line had a lower LFR on its own shots, but did "
            "not replace the record."
            + more("More about this chart", "Results are in the order they reached main, and the LFR axis is "
                   "logarithmic. A lower LFR alone does not replace the record: the entry must claim one and win the "
                   "paired test on the same shots, and a draft significant record replaces no leader. The chart shows "
                   "the same results as the table.") + "</figcaption></figure>")


def compare_link(board, task, rel=""):
    """A link to the task's part of the comparison page, or "" while it has fewer than two valid entries."""
    if len(compared_entries(board, task)) < 2:
        return ""
    return (f"<p><a href='{rel}compare.html#{esc(task)}'>Compare these entries side by side</a>, across both regimes, "
            "with the counts of decoders that ran on the same shots.</p>")


def record_holders(board, task):
    """Who holds the task's reigning record in each regime, in words; one name when both regimes share it."""
    general, own = (leader(board, task, r)[0] for r in REGIMES)
    names = [esc(leader_name(x) or "none") for x in (general, own)]
    if (general or {}).get("id") == (own or {}).get("id"):
        return f"{names[0]} (both regimes)"
    return f"{names[0]} (general) and {names[1]} (instance-specific)"


def time_chart(board, task):
    """The task's chart of LFR against decoding time, over every valid entry that has both, or "".

    Each time category has its own chart: its entries have their own shots, budget and time limit."""
    points = []
    for e in compared_entries(board, task):
        sid, mult = e["submission_id"], time_multiple(task_result(e, task))
        if mult is not None:
            points.append((method_name(sid) or sid if e.get("baseline") else sid,
                           "baseline" if e.get("baseline") else e["training_regime"], mult, _pooled_lfr(e, task)))
    front = list(dict.fromkeys(p[0] for p in pareto_frontier(points))) if len(points) > 1 else []
    label = f"Pooled LFR on {task} against decoding time, as a multiple of serial BP+LSD-0"
    if front:
        label += f". On the Pareto frontier, from fastest to slowest: {', '.join(front)}"
    cat = categories.category_of(task)
    svg = time_svg(points, label, cap=categories.CATEGORIES[cat]["multiplier"] if cat == categories.DEFAULT else None)
    if not svg:
        return ""
    within = f" within {cat} time" if has_categories(board) else ""
    frontier = ("The stepped line is the Pareto frontier: no other dot is both at least as fast and at least as low as "
                f"one on it. On it: {', '.join(map(esc, front))}. It is drawn from the point estimates, and it ranks nothing. "
                if front else "")
    return ("<h2>Accuracy against decoding time</h2><p class=note><b>Reported, not ranked.</b> Lower and further left "
            f"is better. The reigning record{within} is held by {record_holders(board, task)}.</p>"
            "<figure class=progress>" + svg + "<figcaption class=note>"
            + chart_key([KEY_KINDS[k] for k in KEY_KINDS if any(p[1] == k for p in points)] + ([KEY_FRONT] if front else []))
            + frontier + "Time is a multiple of what serial BP+LSD-0 needs for the same number of shots. Each LFR comes from "
            "the entry's own fresh shots, so a small gap between two dots can be chance."
            + more("More about this chart", "The time of serial BP+LSD-0 is predicted from a timing run in the same "
                   "job as the entry, because runners differ in speed and seconds from different jobs cannot be "
                   "compared. For a sharded task, both times are summed over the shards. Both axes are logarithmic."
                   + (" Each time category has its own chart, on its own page, with the results of that category only."
                      if has_categories(board) else ""))
            + "</figcaption></figure>")


DRAFT_CHIP = "<span class='lvl draft'>draft</span>"


def category_label(board, name):
    """", within 1x time" on a board with time categories, or "" while there is only one."""
    return f", within {categories.category_of(name)} time" if has_categories(board) else ""


def limit_rows(board, name):
    """The task's time limit in words, and its page in the other time category, once the board has categories."""
    if not has_categories(board):
        return []
    cat = categories.CATEGORIES[categories.category_of(name)]
    limit = (f"at most {cat['mean_limit']:g}&times; serial BP+LSD-0's time over all the shards, and "
             f"{cat['multiplier']:g}&times; in any one job" if cat["mean_limit"] else
             f"at most {cat['multiplier']:g}&times; serial BP+LSD-0's time in every job")
    others = [f"<a href='{task_href(n)[len('tasks/'):]}'>within {categories.category_of(n)} time</a>"
              for n in siblings(board, name) if n != name]
    return [f"<dt>Time category</dt><dd>{limit}</dd>",
            *([f"<dt>Also ranked</dt><dd>{', '.join(others)}, with its own record</dd>"] if others else [])]


def time_facts(r, v):
    """The entry's time against its category's limit; nothing in the 10x category, whose cap is per job."""
    t = r.get("time")
    if not t:
        return ""
    def said(x):
        return ("not measured" if x["multiple"] is None else f"{x['multiple']:.3f}&times;") + \
            (" (within" if x["met"] else " (over") + f" the limit of {x['limit']:g}&times;)"
    both = v.get("time_pooled")
    return (f"<dt>Time limit</dt><dd>{said(t)} over the seed-A shards"
            + (f"; {said(both)} over seeds A and B" if both else "") + "</dd>")


def code_size(code):
    """The code's size in words: physical qubits, logical qubits and distance."""
    n, k, d = code.split("-")
    return f"{esc(n)} physical qubits, {esc(k)} logical, distance {esc(d)}"


def cap_text(cap):
    hours = cap / 3600
    return f"{cap:,.0f} s" + (f" ({hours:.3g} h)" if hours >= 1 else "")


def detection_rows(board, name, chip, card):
    """Rows for the smallest improvement the shot budget can detect: one row while both regimes share a
    leader, otherwise one per regime. On a card, nothing when the budget or the leader's rate is unknown."""
    same = (leader(board, name, "general")[0] or {}).get("id") == \
        (leader(board, name, "instance_specific")[0] or {}).get("id")
    alpha, rule = alpha_a(board, name), rule_in_force(board)
    rows = []
    for regime in REGIMES[:1] if same else REGIMES:
        found = limits(board, name, regime)
        if not found:
            continue
        near, far = ("none" if x is None else f"{x:.2%}" for x in found)
        label = "" if same else f", {regime_label(regime)}"
        rows.append(f"<dt>Smallest detectable improvement{label}</dt>"
                    f"<dd>{near} (r = {DISCORDANCE[0]:g}) for a decoder that fails much like the leader, "
                    f"{far} (r = {DISCORDANCE[1]:g}) for one that fails very differently{chip}</dd>")
        if not card:
            failures = expected_failures(board, name, regime)
            if failures:
                p5 = ", ".join(f"{record_power(failures, r, 0.05, alpha, rule):.1%} (r = {r:g})" for r in DISCORDANCE)
                p10 = ", ".join(f"{record_power(failures, r, 0.10, alpha, rule):.1%} (r = {r:g})" for r in DISCORDANCE)
                rows.append(f"<dt>Power at 5% / 10% cut{label}</dt>"
                            f"<dd>At expected leader failures F &asymp; {failures:,.0f} per seed: "
                            f"5% cut {p5}; 10% cut {p10}{chip}</dd>")
    if card:
        return rows
    if not rows:
        return [f"<dt>Smallest detectable improvement</dt><dd>unknown while the leader has no failure rate (<a href='{REPO}/RULES.md#shot-budgets'>"
                "RULES.md</a>)</dd>"]
    rows.append("<dt>What that means</dt><dd>The relative cut in LFR that becomes a significant record with "
                f"{POWER:.0%} probability at this shot budget, with a claim's shards pooled (the minimum detectable effect in <a href='{REPO}/RULES.md"
                f"#shot-budgets'>RULES.md</a>). {small_cuts(rule)} The two figures are for "
                f"{DISCORDANCE[0]:g} and {DISCORDANCE[1]:g} shots on which exactly one of the two decoders fails, per "
                "failure of the leader. Two decoders that never fail on the same shot come close to 2, and need a larger "
                "cut still. &ldquo;None&rdquo; means no improvement of that kind reaches it. For information "
                "only: it never changes a verdict.</dd>")
    return rows


def draft_figures(board, name, card=True):
    """Fact-list rows for the task's draft figures: the freeze run's best baseline, shots per basis and the cap."""
    # The banner on every page says these figures are draft, so a card does not repeat it on each row.
    chip = f" {DRAFT_CHIP}" if board["status"] != "frozen" and not card else ""
    rows = []
    # Once frozen, the leader's row gives this rate while its baseline has no official result (freeze_rate).
    base = draft_baseline(board, name) if board["status"] != "frozen" else None
    if base:
        method, base_lfr = base  # the file rounds the rate, so no digits are added to it
        where = freeze_run(board, name, linked=not card)
        rows.append(f"<dt>Best baseline</dt><dd>{esc(method)}, LFR {100 * base_lfr:.3g}% ({where}){chip}</dd>")
    shots, cap = task_budget(board, name)
    shards = board["suite"].get("shards", 1)
    rows.append(f"<dt>Shots per basis</dt><dd>{'pinned at freeze' if not shots else f'{shots:,}{chip}'}</dd>")
    if shards > 1:
        few = categories.baseline_shards(board["suite"], name)
        rows.append(f"<dt>Shards</dt><dd>{shards} of those shots on a claimed task, one otherwise"
                    + (f"; {few} for a baseline that does not hold the record" if few < shards else "") + "</dd>")
    rows += detection_rows(board, name, chip, card)
    rows.append(f"<dt>Time cap</dt><dd>{'pinned at freeze' if not cap else f'{cap_text(cap)}{chip}'}"
                + ("" if card else f" (nominal; each official job calibrates {categories.multiplier(name):g}&times; "
                   "serial BP+LSD-0 on its own runner)") + "</dd>")
    return rows


def leader_rows(board, name):
    """The card's leader and best-LFR rows: one pair when both regimes share the leader and the
    instance-specific regime has no entries of its own, otherwise a pair per regime. A best LFR that is
    not the leader's names the entry it belongs to and says why that entry does not lead. Returns the
    rows, and whether any best LFR is not the leader's."""
    leads = {r: leader(board, name, r)[0] or {} for r in REGIMES}

    others = []

    def lead(regime):
        rate = freeze_rate(board, name, regime, linked=False)
        return esc(leader_name(leads[regime]) or "-") + (f"<br>{rate}, no official result yet" if rate else "")

    def best(regime):
        rows = valid_rows(board, name, regime)
        if not rows:
            return "-"
        e, r = rows[0]
        sid, draft = e["submission_id"], is_draft(e, name)
        out = lfr_pct(r["claimant"]["pooled"]["lfr"]) + (f" {DRAFT_CHIP}" if draft else "")
        if sid == leads[regime].get("id"):
            return out
        others.append(sid)
        shots = r["claimant"]["pooled"]["shots"]
        why = (f"which claimed no record: {shots:,} shots, not put to the paired test" if says_unclaimed(e, name)
               else "not a record" if not is_record(e, name) else "a draft record, which replaces no leader" if draft
               else "a record, but not the current leader")
        return f"{out}<br>by <a href='{entry_href(sid)}'>{esc(leader_name({'id': sid}))}</a>, {why}"

    if leads["general"].get("id") == leads["instance_specific"].get("id") \
            and not valid_rows(board, name, "instance_specific"):
        return [f"<dt>Leader, both regimes</dt><dd>{lead('general')}</dd>",
                f"<dt>Best LFR on the board</dt><dd>{best('general')}</dd>"], bool(others)
    rows = []
    for regime in REGIMES:
        lab = regime_label(regime)
        rows.append(f"<dt>Leader, {lab}</dt><dd>{lead(regime)}</dd>"
                    f"<dt>Best LFR, {lab}</dt><dd>{best(regime)}</dd>")
    return rows, bool(others)


def participate_block(status):
    """Three steps for a newcomer, each linking to its part of SUBMIT.md."""
    steps = [("Write a decoder", "A <code>sinter.Decoder</code> in pure Python, with optional weights of at most "
              "10 MB. It runs on one CPU with no network.", "1-write-the-decoder"),
             ("Test it locally", "Build the suite and the worker image, run the validity checks, then decode one "
              "task against the reigning record.", "2-test-it-locally"),
             ("Open a pull request", "Add one directory, <code>submissions/&lt;id&gt;/</code>, and nothing else. "
              "When the checks pass, a maintainer starts the official run.", "3-open-a-pull-request")]
    # role=list: a list without bullets is not announced as one by every screen reader.
    items = "".join(f"<li class=card><span class=n aria-hidden=true>{i}</span><h3>{t}</h3>"
                    f"<p>{d} <a href='{REPO}/SUBMIT.md#{a}'>How to {t[0].lower()}{t[1:]}</a></p></li>"
                    for i, (t, d, a) in enumerate(steps, 1))
    note = ("" if status == "frozen" else "<p class=note>The suite is not frozen yet, so every result is labelled "
            f"draft. <a href='{REPO}/SUBMIT.md'>SUBMIT.md</a> explains what that means for an entry.</p>")
    return (f"<section class=participate><h2>Participate</h2><ol class=how role=list>{items}</ol>{note}"
            f"<p class=note>Questions: <a href='faq.html'>FAQ</a> &middot; <a href='rules.html'>rules</a>.</p>"
            "</section>")


def stats_strip(board):
    """The board in four figures, under the home page's hero."""
    entries = list(board["entries"].values())
    baselines = sum(1 for e in entries if e.get("baseline"))
    records = [is_draft(e, t) for e in entries if not e.get("baseline")
               for t in (e["envelope"].get("tasks") or {}) if is_record(e, t)]
    per_category = categories.families(board["tasks"])
    base_count = len(categories.tasks_of(board["tasks"]))
    ranked_count = len(board["tasks"])
    budgets = (f"{ranked_count} ranked tasks ("
               + " and ".join(f"{len(names)} within {c} time" for c, names in per_category.items()) + ")"
               if has_categories(board) else "each run in both memory bases")
    drafts = f", {sum(records)} of them draft" if any(records) else ""
    old = sum(1 for e in entries if is_draft(e))
    old = f", {old} of them draft" if old else ""
    cards = [(base_count, "codes" if has_categories(board) else "tasks", budgets),
             (len(entries), "official results", f"{len(entries) - baselines} submitted, {baselines} pinned baseline{'s' if baselines != 1 else ''}{old}"),
             (len(records), "significant records",
              f"<a href='significant-records.html'>every record</a>{drafts}" if records else
              "the pinned baselines still lead"),
             (esc(board["suite"]["version"]), "suite version", f"{esc(board['status'])} "
              f"(<a href='{REPO}/CHANGELOG.md'>changelog</a>)")]
    return "<div class=statsbar>" + "".join(
        f"<div class=stat-card><div class=v>{v}</div><div class=l>{name}</div><div class=sub>{sub}</div></div>"
        for v, name, sub in cards) + "</div>"


def home_page(board):
    status = board["status"]
    P = _shell("Decoder Challenge", "", "Better decoders for quantum error correction. Every entry is a "
               "Sinter decoder in pure Python, run in an isolated container on fresh shots of pinned "
               "memory experiments, and ranked by block logical failure rate, pooled over both memory bases.",
               status, "")
    P.append("<main class=wrap id=main tabindex=-1>")
    P.append(f'<script type="application/ld+json">{json_for_html(dataset_json(board))}</script>')
    P.append(stats_strip(board))
    if board["updated"]:
        P.append(f"<p class=note>Latest result added on <time datetime={board['updated']}>{board['updated']}</time>.</p>")
    P.append(participate_block(status))
    terms = Terms(board)
    P.append(primer(terms))
    P.append("<p class=note>" + terms.link("Each task below is a code, written [[n,k,d]], at one physical error rate. A decoder "
             "is ranked in one of two regimes, general or instance-specific, and each has its own reigning record.")
             + " The <a href='glossary.html'>glossary</a> explains the terms.</p>")
    for track, desc in TRACKS.items():
        if not any(t["track"] == track for t in board["tasks"].values()):
            continue  # color-memory has no task before suite version 0.2
        P.append(f"<section class=track id={esc(track)}><h2>{esc(TRACK_TITLES[track])}</h2><p>{esc(desc)}</p><div class=taskgrid>")
        for name, t in board["tasks"].items():
            if t["track"] != track:
                continue
            n_valid, n_sig = {}, {}
            for regime in REGIMES:
                es = [e for e in board["entries"].values() if in_regime(e, name, regime)]
                n_valid[regime] = {e["submission_id"] for e in es if is_valid(e, name)}
                n_sig[regime] = {e["submission_id"] for e in es if is_record(e, name)}

            def split(n):
                # The total counts distinct entries: a general record that also holds the
                # instance_specific record is listed under both regimes.
                return f"{len(set().union(*n.values()))} ({', '.join(f'{len(n[r])} {regime_label(r)}' for r in REGIMES)})"

            lead_rows, not_leaders = leader_rows(board, name)
            P.append("<div class=taskcard>"
                     f"<h3><a href='{task_href(name)}'>{esc(task_title(t))}"
                     f"{category_label(board, name)}</a></h3>"
                     f"<p>{esc(about_task(t))} {rounds_text(t)}.</p>"
                     "<dl class=facts>" + "".join(lead_rows) +
                     f"<dt>Valid entries</dt><dd>{split(n_valid)}</dd>"
                     f"<dt>Significant records</dt><dd>{split(n_sig)}</dd>"
                     "</dl>"
                     + ("<p class=note>Rates come from different shots. Only a paired test on the same shots replaces "
                        "the leader.</p>" if not_leaders else "")
                     + "<details class=more><summary>Task details</summary><dl class=facts>"
                     f"<dt>Role</dt><dd>{'reference' if t['role'] == 'reference' else 'ranked'}</dd>"
                     f"<dt>Code</dt><dd>{code_size(t['code'])}</dd>"
                     + "".join(draft_figures(board, name)) + "</dl></details></div>")
        P.append("</div></section>")
    baselines = []
    for sid in board["order"]:
        e = board["entries"][sid]
        if not e.get("baseline"):
            continue
        gate = known_answer_gate(e)
        if not gate:
            continue
        status_cell = ("<span class='lvl valid'>passed</span>" if gate.get("passed")
                       else "<span class='lvl invalid'>failed</span>")
        if is_draft(e):
            status_cell += " <span class='lvl draft'>draft</span>"
        if isinstance(gate.get("bases"), dict):
            bases = gate["bases"]
            fx = (bases.get("x") or {}).get("fraction_correct") or {}
            fz = (bases.get("z") or {}).get("fraction_correct") or {}
            baselines.append([f"<a href='{entry_href(sid)}'>{esc(sid)}</a>",
                              _pct(fx.get("no_flip")), _pct(fx.get("flip")),
                              _pct(fz.get("no_flip")), _pct(fz.get("flip")), status_cell])
        else:
            na = "<span class=note>n/a</span>"
            tracks = ", ".join(sorted({t.split(".", 1)[0] for t in (gate.get("tasks") or {})}))
            note = f" <span class=note>(color-only; {esc(tracks) or 'declared tasks'} gate)</span>"
            baselines.append([f"<a href='{entry_href(sid)}'>{esc(sid)}</a>",
                              na, na, na, na, status_cell + note])
    if baselines:
        P.append("<h2>Pinned baselines: single-fault gate</h2>"
                 "<p class=note>Pass rates on the [[25,1,5]] model of the single-fault gate in both groups "
                 "(faults that flip no observable, and faults that flip one or more), in both memory bases. "
                 f"Surface and qLDPC baselines must clear {_pct(board['suite'].get('known_answer_bar', 0.98))} "
                 "in both groups, on this model and on 50 faults per group of each qLDPC task they declare. "
                 "Color-only entries are exempt from [[25,1,5]] and are checked on their declared color tasks "
                 "and the out-of-suite color gate instead. From suite version "
                 "0.2 the tasks' groups are pooled, with at least 90% in each. An entry's "
                 "page shows its rates on the tasks, unless its result is older than that check.</p>")
        P.append(board_table([("Baseline", "Baseline", ""), ("X no-flip", "X no-flip", "num"),
                              ("X flip", "X flip", "num"), ("Z no-flip", "Z no-flip", "num"),
                              ("Z flip", "Z flip", "num"), ("Status", "Status", "")], baselines,
                             "Pinned baselines: single-fault gate"))
    pend = pending_section(board)
    if pend:
        P.append(pend)
    recent = [board["entries"][s] for s in reversed(board["order"])][:8]
    P.append("<h2>Recently evaluated</h2>")
    if recent:
        rows = []
        for e in recent:
            ts = sorted((e["envelope"].get("tasks") or {}))
            recs = [t for t in ts if is_record(e, t)]
            task_links = ", ".join(f"<a href='{task_href(t)}'>{esc(t)}</a>" for t in ts)
            sid_cell = f"<a href='{entry_href(e['submission_id'])}'>{esc(e['submission_id'])}</a>"
            if is_draft(e):
                sid_cell += " <span class='lvl draft'>draft</span>"
            rows.append([sid_cell,
                         esc(regime_label(e['training_regime'])), task_links, esc(', '.join(recs) or '-'),
                         authors_compact([str(a) for a in e.get('authors', [])])])
        P.append(board_table([("Entry", "Entry", ""), ("Regime", "Regime", ""), ("Tasks", "Tasks", ""),
                              ("Significant records", "Significant records", ""), ("Authors", "Authors", "")], rows,
                             "Recently evaluated"))
    else:
        P.append(f"<p>No official results yet. Until the suite is frozen, the reigning records are the pinned "
                 f"baselines; see <a href='{REPO}/SUBMIT.md'>how to submit</a>.</p>")
    P.append(_close())
    return "\n".join(P)


def pending_section(board):
    """Home-page section for entries awaiting official evaluation."""
    items = board.get("pending") or []
    if not items:
        return ""
    rows = []
    for p in items:
        sid = p["submission_id"]
        pr_url = run_href(p.get("pr_url"))
        pr_cell = f"<a href='{pr_url}'>#{esc(p['pr_number'])}</a>" if pr_url and p.get("pr_number") else "-"
        stage = esc(p.get("stage") or p.get("state") or "pending")
        regime = esc(regime_label(p["training_regime"])) if p.get("training_regime") else "-"
        tasks = [str(t).split("@", 1)[0] for t in (p.get("task_ids") or [])]
        task_cell = ", ".join(
            f"<a href='{task_href(t)}'>{esc(t)}</a>" if t in board["tasks"] else esc(t) for t in tasks
        ) or "-"
        authors = authors_compact([str(a) for a in p.get("authors") or []]) if p.get("authors") else "-"
        rows.append([f"<a href='{entry_href(sid)}'>{esc(sid)}</a>", stage, pr_cell, regime, task_cell, authors])
    return ("<h2>Pending official evaluation</h2>"
            "<p class=note>Entries waiting for preflight, an official evaluation run, or a results PR merge. "
            "No official LFR or validity verdict exists yet.</p>"
            + board_table([("Entry", "Entry", ""), ("Stage", "Stage", ""), ("PR", "PR", "num"),
                           ("Regime", "Regime", ""), ("Declared tasks", "Declared tasks", ""),
                           ("Authors", "Authors", "")], rows, "Pending official evaluation"))


def pending_entry_page(board, p):
    """Lightweight stub entry page for an entry awaiting official evaluation."""
    sid = p["submission_id"]
    rel = "../"
    status = board["status"]
    stage = p.get("stage") or p.get("state") or "pending"
    P = _shell(sid, f"entries/{sid}.html",
               f"Pending official evaluation ({esc(stage)}). No official LFR or validity verdict yet.",
               status, rel, crumbs=[("Pending", f"{rel}index.html")])
    P.append("<main class=wrap id=main tabindex=-1>")
    P.append("<p class=note><b>Pending official evaluation.</b> This entry has no official logical failure rate "
             "and no validity verdict yet. The fields below are declared metadata or workflow status only.</p>")
    facts = [f"<dt>Status</dt><dd>{esc(stage)}</dd>"]
    pr_url = run_href(p.get("pr_url"))
    if pr_url and p.get("pr_number"):
        facts.append(f"<dt>Pull request</dt><dd><a href='{pr_url}'>#{esc(p['pr_number'])}</a></dd>")
    if p.get("head_sha"):
        facts.append(f"<dt>Head commit</dt><dd><code>{esc(p['head_sha'])}</code></dd>")
    run_url = run_href(p.get("run_url"))
    if run_url:
        facts.append(f"<dt>Official run</dt><dd><a href='{run_url}'>workflow run</a></dd>")
    if p.get("authors"):
        facts.append(f"<dt>Authors (declared)</dt><dd>{authors_html([str(a) for a in p['authors']])}</dd>")
    if p.get("training_regime"):
        facts.append(f"<dt>Regime (declared)</dt><dd>{esc(regime_label(p['training_regime']))}</dd>")
    if p.get("task_ids"):
        tlinks = ", ".join(
            f"<a href='{task_href(str(t).split('@', 1)[0], rel)}'>{esc(str(t).split('@', 1)[0])}</a>"
            if str(t).split("@", 1)[0] in board["tasks"] else esc(str(t))
            for t in p["task_ids"]
        )
        facts.append(f"<dt>Declared tasks</dt><dd>{tlinks}</dd>")
    if p.get("claims"):
        facts.append(f"<dt>Claims (declared)</dt><dd>{esc(', '.join(str(c) for c in p['claims']))}</dd>")
    P.append("<h2>Entry details</h2><dl class=facts>" + "".join(facts) + "</dl>")
    P.append(_close(rel))
    return "\n".join(P)


def task_page(board, name):
    t = board["tasks"][name]
    rel = "../"
    terms = Terms(board, rel)
    desc = f"{task_title(t)} ({t['track']})."
    if lead_name := leader_name(leader(board, name, "general")[0]):
        desc += f" Reigning general record: {lead_name}."
    P = _shell(f"{task_title(t)}{category_label(board, name)}", f"tasks/{name}.html",
               f"{esc(about_task(t))} {esc(TRACKS[t['track']])}", board["status"], rel,
               description=desc,
               crumbs=[(TRACK_TITLES[t["track"]], f"{rel}index.html#{t['track']}")])
    P.append("<main class=wrap id=main tabindex=-1><h2>Task</h2><dl class=facts>"
             f"<dt>Task id</dt><dd><code>{esc(name)}</code></dd>"
             f"<dt>Code</dt><dd>{code_link(t)}</dd>"
             f"<dt>Track</dt><dd>{esc(TRACK_TITLES[t['track']])} (<code>{esc(t['track'])}</code>)</dd>"
             f"<dt>Noise</dt><dd>{esc(noise_text(t))}</dd>"
             + (f"<dt>Rounds</dt><dd>{t['gate_rounds'][0]} before the gate and {t['gate_rounds'][1]} after</dd>" if t.get("gate_rounds")
                else f"<dt>Rounds</dt><dd>{esc(t['code'].split('-')[2])} (the code distance)</dd>"))
    if others := same_code(board["tasks"], name):
        P.append("<dt>Same code</dt><dd>" + ", ".join(f"<a href='{task_href(n)[len('tasks/'):]}'>{esc(task_title(board['tasks'][n]))}"
                                                      "</a>" for n in others)
                 + f", {'each ' if len(others) > 1 else ''}with its own record</dd>")
    for basis, b in sorted(t["bases"].items()):
        P.append(f"<dt>{basis} {'basis' if t.get('gate_rounds') else 'memory'}</dt><dd><code>{esc(b['id'])}</code>"
                 + (f": {b['detectors']} detectors, {b['observables']} observables, {b['mechanisms']:,} mechanisms"
                    if "mechanisms" in b else "") + "</dd>")
    P.append("".join(limit_rows(board, name) + [
        terms.link(row) if row.startswith(("<dt>Shards", "<dt>What that means")) else row
        for row in draft_figures(board, name, card=False)])
             + f"<dt>Source</dt><dd><a href='{REPO}/suite/suite.json'>suite/suite.json</a>, "
             f"<a href='{REPO}/suite/tasks/MANIFEST.json'>MANIFEST.json</a></dd></dl>")
    P.append("<h2>Board</h2><div class=note><p>" + terms.link("The reigning record comes first, then any earlier records, "
             "newest first. Other entries are sorted by LFR for convenience. Only a significant record, judged by a paired "
             "test on shared shots, replaces the reigning record.") + "</p>"
             + more("What the columns mean", terms.link("Block LFR is the only ranked figure. The per-basis ranges are 95% intervals. Time is a multiple of serial "
                    "BP+LSD-0's in the same job, with the seconds below it. &epsilon;<sub>r</sub> = "
                    "1 &minus; (1 &minus; P<sub>B</sub>)<sup>1/R</sup> is the failure rate per round, and "
                    "Q = k / &epsilon;<sub>r</sub> is a custom quop proxy heuristic (not a direct MegaQuOp count; it scales "
                    "linearly with k logical qubits) and both assume independent rounds. Time, &epsilon;<sub>r</sub>, "
                    "Q and peak memory are reported, never ranked."))
             + "</div>")
    P.append(regime_tables(board, name, rel))
    pending_here = [p for p in (board.get("pending") or [])
                    if any(str(t).split("@", 1)[0] == name for t in (p.get("task_ids") or []))]
    if pending_here:
        links = ", ".join(
            f"<a href='{entry_href(p['submission_id'], rel)}'>{esc(p['submission_id'])}</a> "
            f"({esc(p.get('stage') or p.get('state') or 'pending')})"
            for p in pending_here
        )
        P.append(f"<p class=note><b>Pending official evaluation:</b> {links}. No official LFR or validity verdict yet.</p>")
    P.append(compare_link(board, name, rel))
    P.append(time_chart(board, name))
    P.append(_close(rel))
    return "\n".join(P)


# The checks whose key in the envelope is not what they are called on the page.
CHECK_NAMES = {"known_answer": "single faults", "two_faults": "two faults at once", "unseen_model": "out-of-suite surface code",
               "out_of_suite_qldpc": "out-of-suite qLDPC code",
               "out_of_suite_color": "out-of-suite color code",
               "out_of_suite_gate": "out-of-suite transversal CNOT", "redecode": "official shots decoded again"}


def _fault_rates(gate):
    """'X no-flip 100.0%, flip 99.0% ...' for each basis of one single-fault gate, or '' without rates."""
    parts = []
    bases = gate.get("bases") if isinstance(gate.get("bases"), dict) else {}
    for b in sorted(bases):
        info = bases[b] if isinstance(bases[b], dict) else {}
        fc = info.get("fraction_correct") if isinstance(info.get("fraction_correct"), dict) else {}
        seg = f"{esc(b.upper())} no-flip {_pct(fc.get('no_flip'))}, flip {_pct(fc.get('flip'))}"
        if info.get("empty_syndrome_trivial") is False:
            seg += " (empty syndrome failed)"
        parts.append(seg)
    return " &middot; ".join(parts)


def _check_rates(name, v):
    """The pass rates behind a check that decodes single faults, as HTML, or "" for any other check."""
    if name == "two_faults":
        return "<br>".join([f"Bar {_pct(v['bar'])} in each basis"] + [
            f"{esc(code)}, {m['shots_per_basis']:,} shots per basis: {'passed' if m['passed'] else 'failed'}: "
            + (", ".join(f"{esc(b.upper())} {_pct(k / m['shots_per_basis'])}" for b, k in sorted(m["correct"].items())) if "correct" in m
               else esc(str(m.get("reason") or "no result")))
            for code, m in sorted(v["models"].items())])
    if name not in ("known_answer", "out_of_suite_qldpc", "out_of_suite_color", "out_of_suite_gate"):
        return ""
    lines = []
    rates = _fault_rates(v)
    if rates:
        bar = v.get("bar")
        lines.append((f"Bar {_pct(bar)}: " if isinstance(bar, (int, float)) else "") + rates)
    for task, gate in sorted((v.get("tasks") if isinstance(v.get("tasks"), dict) else {}).items()):
        if isinstance(gate, dict):
            own = _fault_rates(gate) or esc(str(gate.get("reason") or "no result"))
            lines.append(f"{esc(task)}: {'passed' if gate.get('passed') else 'failed'}: {own}")
    for track, p in sorted((v.get("pooled") if isinstance(v.get("pooled"), dict) else {}).items()):
        lines.append(f"{esc(track)}, all sampled faults together: {'passed' if p.get('passed') else 'failed'}: "
                     f"{_pct(p['correct'] / p['faults'])} ({p['correct']:,} of {p['faults']:,})")
    return "<br>".join(lines)


def checklist(checks):
    """The validity checks, one line each. A check's pass rates open below it, and are open already if it failed."""
    items = []
    for name, v in checks.items():
        passed, rates = bool(v.get("passed")), _check_rates(name, v)
        items.append(f"<li>{check_mark(passed)}<div><b>{esc(CHECK_NAMES.get(name, name.replace('_', ' ')))}</b>: "
                     f"{'passed' if passed else 'failed'}" + (f": {esc(v['reason'])}" if v.get("reason") else "")
                     + (f"<details class=more{'' if passed else ' open'}><summary>Pass rates</summary><p>{rates}</p></details>"
                        if rates else "") + "</div></li>")
    return f"<ul class=checklist role=list>{''.join(items)}</ul>"


def fresh_pair_note(url):
    """The note on a task whose result comes from the attempt's fresh-seed-pair run, not its first."""
    return (f"<p class=note>From the attempt's {run_link(url, 'fresh-seed-pair run')}: the reigning record was "
            "DNF in the first run, so the claim was rerun on fresh seeds A and B as the same attempt.</p>")


def rescore_line(r):
    """When the result was last re-scored from its archived arrays, flagged if that failed."""
    when = f"{run_link(r['run_url'], 'Last re-scored')} on {esc(r['date'])}" if run_href(r["run_url"]) \
        else f"Last re-scored on {esc(r['date'])}"
    if r["passed"]:
        return f"<p>{when} from its archived arrays: it matches the published result.</p>"
    return (f"<p><span class='lvl invalid'>re-score failed</span> {when}: the published result could not be "
            "recomputed from its archived arrays.</p>")


def held_out_section(held):
    """The held-out codes an official run drew for a general entry, or nothing. Reported, never ranked."""
    if not held:
        return ""
    rows = []
    for code, r in sorted(held.items()):
        if r.get("missing"):
            rows.append([esc(code), "-", f"No result: {esc(r['missing'])}", "-", "-"])
            continue
        cl, ref = r["decoders"]["claimant"], r["decoders"]["reference"]
        pair = r.get("paired")
        rows.append([esc(code), f"{r['p']:g}",
                     *(f"DNF: {esc(d.get('error') or 'no result')}" if d.get("dnf") else _counts(d["pooled"])
                       for d in (cl, ref)),
                     f"{pair['wins']:,} / {pair['losses']:,}" if pair else "-"])
    return ("<h2>Held-out codes</h2><p>Codes in no task, drawn at random from the "
            f"<a href='{REPO}/suite/held_out.json'>public pool</a> once the submission was fixed. Reported, never "
            "ranked. Both decoders ran on the same shots.</p>"
            + board_table([("Code", "Code", ""), ("p", "p", "num"), ("This entry, LFR", "This entry, LFR", "num"),
                           ("Serial BP+LSD-0, LFR", "Serial BP+LSD-0, LFR", "num"),
                           ("Shots only it / only BP+LSD-0 gets right", "Shots only it / only BP+LSD-0 gets right", "num")],
                          rows, "Held-out codes"))


def reported_section(results):
    """The reported-only tasks an official run decoded, or nothing. Never ranked."""
    if not results:
        return ""
    rows, drifted, refused = [], False, False
    for name, r in sorted(results.items()):
        if r.get("missing"):
            rows.append([esc(name), "-", f"No result: {esc(r['missing'])}", "-", "-"])
            continue
        cl, ref = r["decoders"]["claimant"], r["decoders"]["reference"]
        pair, about = r.get("paired"), esc(r.get("about") or "")
        if r.get("mismatched"):
            drifted, about = True, f"{about} <b>Mismatched model.</b>"
        own, base = (f"DNF: {esc(d.get('error') or 'no result')}" if d.get("dnf") else _counts(d["pooled"])
                     for d in (cl, ref))
        refused = refused or bool(cl.get("dnf") and not cl.get("timed_out"))
        rows.append([f"{esc(name)}<br>{about}", f"{r['p']:g}", own, f"{esc(ref['id'])}: {base}",
                     f"{pair['wins']:,} / {pair['losses']:,}" if pair else "-"])
    note = (" On a task marked <b>mismatched model</b>, the shots were sampled from another circuit than the one "
            "the decoders' error model describes, and p is the model's." if drifted else "")
    note += (" A decoder that stops with an error is shown as DNF, with the end of its message. Some decoders cannot "
             "read every task's error model: a matching decoder may need errors that are decomposed into edges."
             if refused else "")
    return ("<h2>Reported-only tasks</h2><p>Reported, never ranked: nothing here counts towards a record, a claim or "
            f"validity. Both decoders ran on the same shots.{note}</p>"
            + board_table([("Task", "Task", ""), ("p", "p", "num"), ("This entry, LFR", "This entry, LFR", "num"),
                           ("Reference, LFR", "Reference, LFR", "num"),
                           ("Shots only it / only the reference gets right",
                            "Shots only it / only the reference gets right", "num")], rows,
                          "Reported-only tasks"))


# What an entry may declare as provenance.kind (schemas/submission.schema.json).
KINDS = {"original": "the author's own method", "reimplementation": "implements a published method",
         "extension": "changes a published method, or combines it with others"}


def entry_page(board, sid):
    e = board["entries"][sid]
    env = e["envelope"]
    rel = "../"
    href = run_href(e.get("run_url"))
    run = f"<a href='{href}'>this official run</a>" if href else "an official run"
    tasks_dict = env.get("tasks") or {}
    rec_count = sum(1 for t in tasks_dict if is_record(e, t))
    desc = f"{sid} ({regime_label(e['training_regime'])}): evaluated on {len(tasks_dict)} task(s)"
    if rec_count:
        desc += f", {rec_count} significant record(s)"
    desc += "."
    P = _shell(sid, f"entries/{sid}.html", f"A <b>{esc(regime_label(e['training_regime']))}</b> decoder, evaluated in "
               f"{run}.", board["status"], rel, description=desc)
    P.append("<main class=wrap id=main tabindex=-1>")
    badge_url = f"{SITE_URL}/badges/{sid}.json"
    shields_url = f"https://img.shields.io/endpoint?url={badge_url}"
    P.append(f"<p class=note><b>Badge:</b> <code>{esc(shields_url)}</code></p>")
    if e.get("previous_run_url"):
        prev_sha = e.get("previous_envelope_sha256")
        prev_sha_s = f" (envelope SHA-256 <code>{esc(str(prev_sha))}</code>)" if prev_sha else ""
        P.append(f"<p>This result replaces an earlier {run_link(e['previous_run_url'], 'official run')} of the same "
                 f"entry{prev_sha_s}, through a deliberate rerun.</p>")
    archive = e.get("arrays_archive") or {}
    archive_href = run_href(archive.get("url"))
    if archive_href:
        P.append(f"<p>The run's detection events, observables and per-shot failure masks are archived "
                 f"<a href='{archive_href}'>here</a> (SHA-256 <code>{esc(str(archive.get('sha256', '')))}</code>). "
                 f"<code>python evaluator/evaluate.py rescore</code> recomputes this result from them. Newer archives "
                 "also hold the detector error models the decoders read, in <code>models/</code>: with those you can "
                 "run another decoder on the same shots without building the suite.</p>")
    for n, run in enumerate(e.get("fresh_seed_pair_runs") or [], 1):
        ra = run.get("arrays_archive") or {}
        ra_href, rrun = run_href(ra.get("url")), run_link(run.get("run_url"), "fresh-seed-pair run")
        if ra_href:
            P.append(f"<p>The arrays of the attempt's {rrun} are archived <a href='{ra_href}'>here</a> "
                     f"(SHA-256 <code>{esc(str(ra.get('sha256', '')))}</code>); "
                     f"<code>rescore --run {n}</code> recomputes that run from them.</p>")
    xa = (e.get("extras") or {}).get("arrays_archive") or {}
    if run_href(xa.get("url")):
        P.append(f"<p>The arrays of its held-out codes and reported-only tasks are archived "
                 f"<a href='{run_href(xa['url'])}'>here</a> (SHA-256 <code>{esc(str(xa.get('sha256', '')))}</code>).</p>")
    if e.get("rescore"):
        P.append(rescore_line(e["rescore"]))
    checks = env.get("checks") or {}
    if checks:
        P.append("<h2>Validity checks</h2>" + checklist(checks.get("checks", {})))
    P.append("<h2>Results</h2>")
    terms = Terms(board, rel)
    task_runs = env.get("task_runs") or {}
    for task in sorted(set(task_runs) - set(env.get("tasks") or {})):
        # A fresh-seed-pair run that decoded nothing on the task (its validity checks failed, say).
        v = (env.get("verdicts") or {}).get(task) or {}
        P.append(f"<h3><a href='{task_href(task, rel)}'>{esc(task)}</a></h3>{fresh_pair_note(task_runs[task])}"
                 f"<p>No result from that run: {esc(v.get('reason') or 'no decode on record')}.</p>")
    for task, r in sorted((env.get("tasks") or {}).items()):
        cl = r["claimant"]
        P.append(f"<h3><a href='{task_href(task, rel)}'>{esc(task)}</a> {chips(e, task)}</h3>")
        if task in task_runs:
            P.append(fresh_pair_note(task_runs[task]))
        if cl.get("dnf") or not cl.get("pooled"):
            P.append(f"<p>DNF: {esc(cl.get('error') or 'no result')}</p>"
                     "<dl class=facts>" + "".join(runner_facts(r)) + "</dl>")
            continue
        P.append(claim_flow(env, task, terms))
        P.append(result_facts(env, task, r, shared_record(board, env, task), record_apart(board, e, task), rel))
    P.append(held_out_section(env.get("held_out")))
    P.append(reported_section(env.get("reported")))
    dec = e.get("declared") or {}
    prov = dec.get("provenance") if isinstance(dec.get("provenance"), dict) else {}
    P.append("<h2>Declared by the submitter</h2><p class=note>Not checked by the evaluator.</p><dl class=facts>"
             f"<dt>Authors</dt><dd>{authors_html([str(a) for a in e.get('authors', [])])}</dd>"
             f"<dt>Decoder</dt><dd><code>{esc(e.get('decoder', '-'))}</code></dd>"
             f"<dt>Description</dt><dd>{esc(dec.get('description', '-'))}</dd>")
    src = prov.get("source_repository")
    if isinstance(src, str):
        try:
            P.append(f"<dt>Source</dt><dd><a href='{safe_url(src, allow_relative=False)}' rel=nofollow>{esc(src)}</a>"
                     f" at <code>{esc(prov.get('source_revision', '?'))}</code></dd>")
        except ValueError:
            P.append(f"<dt>Source</dt><dd>{esc(src)} (not a web link)</dd>")
    for key, label in (("agent_model", "AI model"), ("agent_harness", "AI tool")):
        if isinstance(prov.get(key), str) and prov[key]:
            P.append(f"<dt>{label}</dt><dd>{esc(prov[key])}</dd>")
    if isinstance(prov.get("kind"), str) and prov["kind"] in KINDS:
        P.append(f"<dt>Kind of entry</dt><dd>{KINDS[prov['kind']]}</dd>")
    paper = prov.get("paper")
    if isinstance(paper, str) and paper:
        try:
            link = safe_url(paper, allow_relative=False) if paper.startswith("https://") else None
        except ValueError:
            link = None
        P.append(f"<dt>Paper</dt><dd><a href='{link}' rel=nofollow>{esc(paper)}</a></dd>" if link else
                 f"<dt>Paper</dt><dd>{esc(paper)} (not a web link)</dd>")
    P.append("</dl>")
    P.append("<p class=note>People check these rules when they review the pull request, not the evaluator: any neural "
             "network is readable in the entry's Python, weight files hold only parameters and lookup tables, and the "
             "declared training regime fits the method.</p>")
    if e.get("note_md"):
        P.append("<h2>Notes from the authors</h2><p class=note>Written by the authors in "
                 f"<a href='{REPO}/notes/{esc(sid)}.md'>notes/{esc(sid)}.md</a>; not checked by the evaluator."
                 f"</p><div class=notebox><div class=notebody>{md_to_html(e['note_md'])}</div></div>")
    P.append("<h2>Cite this entry</h2><p class=note>To cite the whole board, use "
             f"<a href='{REPO}/CITATION.cff'>CITATION.cff</a>.</p>"
             f"<div class=codeblock><pre><code>{esc(bibtex(board, sid))}</code></pre></div>")
    P.append(f"<p><a href='{REPO_ROOT}/tree/main/submissions/{esc(sid)}'>submission</a> &middot; "
             f"<a href='{REPO}/board/results/{esc(sid)}.json'>result envelope</a></p>")
    P.append(_close(rel))
    return "\n".join(P)


def _counts(pooled):
    if not pooled or pooled.get("failures") is None:
        return "-"
    return f"{lfr_pct(pooled.get('lfr'))} ({pooled['failures']:,} / {pooled['shots']:,})"


def _pct(x):
    return "-" if x is None else f"{x:.1%}"


def _cap(dec, fallback=None):
    """A decoder's time cap and, when its own job calibrated it, how. Each decoder record carries the
    calibration of the job that decoded it; ``fallback`` is the task-level one of older results."""
    cap = dec.get("cap_seconds")
    if not isinstance(cap, (int, float)):
        return "-"
    cal = dec.get("cap_calibration") or fallback
    out = f"{cap:,.0f} s"
    if isinstance(cal, dict) and isinstance(cal.get("predicted_serial_seconds"), (int, float)):
        mult = cal.get("multiplier", 10)
        out += (f", {mult:g}&times; serial BP+LSD-0 calibrated on this runner ({cal['predicted_serial_seconds']:,.0f} s "
                f"predicted from {cal.get('shots_per_basis', 0):,} shots per basis)")
        if cal.get("clamped"):
            out += ", held to the ceiling"
    return out


def runner_facts(r):
    """The claimant's time cap and runner CPU, as fact-list rows: shown for DNF results too."""
    cl = r["claimant"]
    sa = r.get("stage_a") or {}
    cpu = cl.get("cpu_model") or (sa.get("environment") or {}).get("cpu_model") or "-"
    shards = len(sa.get("shards") or [])
    note = f"<dt>Shards</dt><dd>{shards}, pooled; the seconds, time cap and CPU are those of the one closest to its cap</dd>"
    return ([note] if shards else []) + [f"<dt>Time cap</dt><dd>{_cap(cl, sa.get('cap_calibration'))}</dd>",
            f"<dt>Runner CPU</dt><dd>{esc(str(cpu))}</dd>"]


def _seconds(t):
    """A short time in the unit that suits it: 0.0000123 -> '12.3 &micro;s'."""
    for unit, scale in (("s", 1), ("ms", 1e3), ("&micro;s", 1e6)):
        if t * scale >= 1 or scale == 1e6:
            return f"{t * scale:.3g} {unit}" if t * scale < 100 else f"{t * scale:,.0f} {unit}"


def shot_time_facts(cl):
    """The times of single shots, as one fact-list row; none for a result from before suite version 0.2."""
    st = cl.get("shot_times")
    if not st:
        return ""
    batch = st.get("batch_seconds_per_shot")
    batch = f" In the batch run: {_seconds(batch)} per shot on average, self-reported." if batch else ""
    if st.get("missing"):
        return f"<dt>One shot at a time</dt><dd>No figures: {esc(st['missing'])}.{batch} Reported, never ranked</dd>"
    each = " &middot; ".join(f"{label} {_seconds(st[key])}" for label, key in (
        ("p50", "p50_seconds"), ("p95", "p95_seconds"), ("p99", "p99_seconds"), ("max", "max_seconds")) if key in st)
    n = sum(st["shots"].values())
    return (f"<dt>One shot at a time</dt><dd>{each}, over {n:,} shots, self-reported.{batch} A decoder that works in "
            "batches looks slower one shot at a time. Reported, never ranked</dd>")


def basis_facts(v):
    """The per-basis condition of a verdict, as one fact-list row; none for a result judged before 0.2."""
    pb = v.get("per_basis")
    if not pb:
        return ""
    each = " &middot; ".join(f"{esc(b)} {_pct(x['reduction'])}{'' if x['holds'] else ' (too much worse)'}"
                             for b, x in sorted(pb["bases"].items()))
    return (f"<dt>Reduction per basis, seeds A+B</dt><dd>{each}; {'holds up' if pb['met'] else 'does not hold up'} in "
            + (f"both bases (at most {pb['margin']:.0%} worse than the leader in each)</dd>" if len(pb["bases"]) > 1 else
               f"its only basis (at most {pb['margin']:.0%} worse than the leader)</dd>"))


def record_row(r, shared, apart, stop=None, rel=""):
    """The fact-list row of the reigning record next to an entry's own rate. shared: site_data.shared_record; apart:
    site_data.record_apart, for a run that did not decode the record; stop: site_data.stopped_early."""
    if shared:
        own = (f"; decoded once for the baselines of this run, in the result of <code>{esc(shared[0])}</code>"
               + ("" if shared[1] else ", which is not on the board"))
        return f"<dt>Reigning record, same shots</dt><dd>{_counts((shared[1] or {}).get('pooled'))}{own}</dd>"
    if apart:
        rid, po = apart
        name = f"<a href='{entry_href(rid, rel)}'>{esc(rid)}</a>" if po else f"<code>{esc(rid)}</code>"
        runs = "runs, fixed before this one" if stop else "run"
        rate = (f"{_counts(po)}, from {name}'s own official {runs}. The two rates come from different shots, so they are "
                "not a paired comparison" if po else f"{name}, which has no other official result on the board")
        why = "the claim stopped early" if stop else "the entry claims none on this task"
        return f"<dt>Reigning record, other shots</dt><dd>{rate}. This run did not decode the record, because {why}</dd>"
    ld = r.get("leader") or {}
    own = ("; this entry held the record when the run started, and one decode gives both rows"
           if ld.get("same_decode_as") == "claimant" else "")
    return f"<dt>Reigning record, same shots</dt><dd>{_counts(ld.get('pooled'))}{own}</dd>"


def self_reported_rows(reported):
    """The submission's own figures as key and value pairs, or "-". They are text a submission wrote, so all is escaped."""
    if not isinstance(reported, dict) or not reported:
        return "-" if not reported else esc(json.dumps(reported, sort_keys=True))
    rows = []
    for key, v in sorted(reported.items()):
        seconds = str(key).endswith("_seconds")
        name = str(key).removesuffix("_seconds").replace("_", " ")
        number = isinstance(v, (int, float)) and not isinstance(v, bool)
        value = (f"{v:,.4g}" if abs(v) < 1000 else f"{v:,.0f}") if number else v if isinstance(v, str) else json.dumps(v, sort_keys=True)
        rows.append(f"<dt>{esc(name[:1].upper() + name[1:])}</dt><dd>{esc(value)}{' s' if seconds and number else ''}</dd>")
    return f"<dl class=kv>{''.join(rows)}</dl>"


def fact_card(title, rows):
    """One titled card of an entry's fact list, or "" when it has no rows."""
    rows = "".join(rows)
    return f"<section class=factcard><h4>{title}</h4><dl class=facts>{rows}</dl></section>" if rows else ""


def result_facts(env, task, r, shared=None, apart=None, rel=""):
    """The facts of one task result in four cards: accuracy, cost, the significance test and the derived figures."""
    cl = r["claimant"]
    po = cl["pooled"]
    d = r.get("derived") or {}
    a = (env.get("stage_a") or {}).get(task) or {}
    v = (env.get("verdicts") or {}).get(task) or {}
    wall = "-" if cl.get("wall_seconds") is None else f"{cl['wall_seconds']:,.0f} s"
    mult = time_multiple(r)
    mem = "-" if not cl.get("peak_memory_bytes") else f"{cl['peak_memory_bytes'] / 2**20:,.0f} MB"
    er_ci = d.get("per_round_failure_rate_ci95") or [None, None]
    accuracy = [
        f"<dt>Block LFR</dt><dd>{lfr_pct(po['lfr'])} ({po['failures']:,} / {po['shots']:,}; 95% {interval(po)})</dd>",
        f"<dt>Per basis</dt><dd>{per_basis(r).replace('<br>', ' &middot; ')}</dd>",
        record_row(r, shared, apart, stopped_early(env, task), rel)]
    cost = [
        f"<dt>Wall-clock</dt><dd>{wall}, measured by the evaluator"
        + (f"; {times(mult)} serial BP+LSD-0 in the same job" if mult is not None else "") + "</dd>",
        time_facts(r, v),
        *runner_facts(r),
        f"<dt>Peak memory</dt><dd>{mem}, measured by the evaluator</dd>",
        f"<dt>Self-reported</dt><dd class=selfrep>{self_reported_rows(cl.get('self_reported'))}</dd>",
        shot_time_facts(cl)]
    derived = [
        f"<dt>&epsilon;<sub>r</sub></dt><dd>{rate(d.get('per_round_failure_rate'))}"
        + (f" (95% {rate(er_ci[0])} &ndash; {rate(er_ci[1])})" if er_ci[1] is not None else "")
        + ", derived, never ranked</dd>",
        f"<dt>Quop proxy (k/&epsilon;<sub>r</sub>)</dt><dd>{q_cell(d.get('memory_quop_proxy')).replace('<br>', ' ')}, derived heuristic, never ranked</dd>"]
    F = []
    if a.get("claimed") and not a.get("stopped_early"):
        F.append("<dt>Seed A, paired</dt><dd>"
                 + (f"{a['wins']:,} wins, {a['losses']:,} losses; " if "wins" in a else "")
                 + (f"p = {a['p']:.2e}" if isinstance(a.get("p"), (int, float)) else "p = -")
                 + (f"; reduction {_pct(a.get('reduction'))}" if "reduction" in a else "")
                 + (f"; Holm {'rejects' if a.get('holm_rejects') else 'does not reject'}" if "holm_rejects" in a else "")
                 + "</dd>")
    sb = r.get("stage_b") or {}
    if sb:
        F.append(f"<dt>Seed B, claimant</dt><dd>{_counts((sb.get('claimant') or {}).get('pooled'))}</dd>"
                 f"<dt>Seed B, reigning record</dt><dd>{_counts((sb.get('leader') or {}).get('pooled'))}</dd>")
    if "p_seed_b" in v:
        F.append(f"<dt>Seed B p-value</dt><dd>{v['p_seed_b']:.2e}</dd>")
    if v.get("reduction_pooled") is not None:
        F.append(f"<dt>Reduction, seeds A+B</dt><dd>{_pct(v['reduction_pooled'])}</dd>")
    F.append(basis_facts(v))
    if v:
        why = v.get("reason") or v.get("note")
        if not why and not v.get("significant_record") and claimed_no_record({"envelope": env}, task):
            why = "no record was claimed on this task, so the paired test was not run"
        F.append(f"<dt>Verdict</dt><dd>{'significant record' if v.get('significant_record') else 'not a significant record'}"
                 + (f": {esc(why)}" if why else "") + "</dd>")
    if "replaces_instance_specific" in v:
        vi = v.get("against_instance_specific") or {}
        why = vi.get("reason") or vi.get("note")
        F.append("<dt>Instance-specific leader</dt><dd>"
                 + (("not replaced: the record beat it, but a draft record never replaces a reigning record"
                     if env.get("label") == "draft" else "replaced: the record also beat it")
                    if v["replaces_instance_specific"] else "not replaced")
                 + (f" (seeds A+B reduction {_pct(vi['reduction_pooled'])})" if vi.get("reduction_pooled") is not None else "")
                 + (f": {esc(why)}" if why else "") + "</dd>")
        if vi.get("per_basis") and vi["per_basis"] != v.get("per_basis"):
            F.append(basis_facts(vi).replace("<dt>Reduction per basis", "<dt>Instance-specific leader, reduction per basis"))
    return ("<div class=factgrid>" + fact_card("Accuracy", accuracy) + fact_card("Cost", cost)
            + fact_card("Significance test", F) + (fact_card("Derived", derived) if d or not r["claimant"].get("pooled") else "") + "</div>")


def rules_page(board):
    P = _shell("Rules", "rules.html", f"How entries are evaluated and ranked. <a href='{REPO}/RULES.md'>RULES.md</a> "
               "and the evaluator in <code>evaluator/</code> are binding.", board["status"], "")
    P.append("<main class=wrap id=main tabindex=-1>")
    terms = Terms(board)
    P.append("<h2>Valid</h2><p>" + terms.link("The decoder gets at least 98% of single faults right in each of two "
             "groups (faults that flip no observable, and faults that flip one), in both bases. From suite version 0.2, the "
             "groups sampled from the declared tasks need 98% together and 90% each. It returns correctly "
             "shaped output, including on an empty syndrome, and passes the smoke check. It is deterministic and "
             "consistent under shot permutation. It finishes every shot within the task's cap, and its LFR is below "
             "the all-zeros decoder's on the same shots. A <code>general</code> entry is tested on the "
             "single faults of [[25,1,5]] and of each qLDPC task it declares, and an <code>instance_specific</code> one "
             "on those of its declared tasks alone. From suite version 0.3, an entry also gets at least 98% of shots with two faults at once right. A <code>general</code> entry also passes public smoke checks on "
             "codes in no ranked task.") + "</p>")
    P.append("<h2>Ranked</h2><p>" + terms.link("Block logical failure rate: the fraction of shots in which any logical observable "
             "is predicted wrongly, pooled over the X and Z memory bases, on the full declared shot set. "
             "<code>general</code> and <code>instance_specific</code> entries are ranked separately.") + "</p>")
    rule, later = rule_in_force(board), record_rule.RULES[-1]
    margin = rule.basis_margin
    over = family_text(board["tasks"])
    stop = early_stop.MARGIN[0] / early_stop.MARGIN[1] - 1
    P.append("<h2 id=significant-record>Significant record</h2><p>" + terms.link("An entry that claims a record on a task is "
             "tested against the reigning record, on the same fresh shots. It must pass every step:") + "</p>"
             + rule_flow(rule_steps(over, rule), terms, "Significant record")
             + "<ul class=points>"
             + ("" if margin is not None else
                f"<li><b>From suite version 0.2,</b> one more step: on seeds A and B pooled, the entry may fail at most {record_rule.of('0.2.0').basis_margin:.0%} more "
                "often than the reigning record in either memory basis.</li>")
             + f"<li><b>The test:</b> one-sided, exact and paired. The error level of {rule.family_alpha:g} is family-wise over {over}.</li>"
             + (f"<li><b>From suite version {later.since[0]}.{later.since[1]},</b> that level is {later.family_alpha:g}, and the cut must be at least "
                f"{later.bar:.0%}, on seeds A and B pooled only.</li>" if rule.since < later.since else "")
             + "<li><b>Only claimed tasks</b> are tested. Each author has at most three attempts per "
             f"{'task and task version' if margin is None else 'task, time category and task version'}.</li>"
             "<li><b>A <code>general</code> record</b> also replaces the <code>instance_specific</code> leader if it passes "
             "the same rule against that leader on the same shots.</li>"
             f"<li><b>{'From suite version 0.2,' if margin is None else 'Early stop:'}</b> a claim ends early if the entry fails on seed A over {stop:.0%} more often "
             f"than the record is known to. An author's first {early_stop.FREE_STOPS} stopped claims per "
             "task and task version use no attempt, and each later one uses one.</li></ul>")
    P.append(f"<h2 id=time-categories>Time categories{', from suite version 0.2' if margin is None else ''}</h2><p>A task "
             f"{'can then' if margin is None else 'can'} have two records: the most accurate decoder "
             f"within 10 times serial BP+LSD-0's time{', as today' if margin is None else ''}, and the most accurate one that is about as fast as serial BP+LSD-0. An "
             "entry claims each by name, and each has its own shots, attempts and test family. In the 1x category, the "
             f"time counted is the total over all shards, and it may be at most {categories.CATEGORIES['1x']['mean_limit']:g} "
             "times serial BP+LSD-0's in the same jobs, on seed A alone and on seeds A and B together. "
             f"A single shard is stopped only at {categories.CATEGORIES['1x']['multiplier']:g} times.</p>")
    P.append("<h2>Reported, never ranked</h2><p>" + terms.link("Wall-clock, also as a multiple of serial BP+LSD-0's in "
             "the same job, and peak memory, both measured by the evaluator; the "
             "compile and decode split, self-reported; from suite version 0.2, the time per shot when shots are decoded "
             "one at a time (median, 95th and 99th percentiles, maximum), self-reported; the per-round failure rate "
             "and the memory quop proxy.") + "</p>")
    P.append("<h2 id=evidence-levels>Evidence levels</h2><p>Each valid task result carries a summary chip showing how much "
             "checking it cleared. An invalid or DNF task shows no level:</p><ul class=points>"
             "<li><b><code>structurally valid</code></b>: output shape, empty syndrome, smoke check and determinism passed.</li>"
             "<li><b><code>correctness checked</code></b>: passed structural and single-fault correctness checks.</li>"
             "<li><b><code>statistically validated</code></b>: valid on the full declared shot budget. This does <b>not</b> "
             "mean the entry beat the reigning record.</li>"
             "<li><b><code>reproduced</code></b>: a significant record that cleared seed A, the effect-size bar and seed-B "
             "replication.</li></ul>")
    P.append(_close())
    return "\n".join(P)


def significant_records_page(board):
    P = _shell("Significant records", "significant-records.html", "Entries that cleared the significance rule, in "
               "the order their results reached the board.", board["status"], "")
    P.append("<main class=wrap id=main tabindex=-1>")
    rows = [(board["entries"][s], t) for s in board["order"]
            for t in sorted(board["entries"][s]["envelope"].get("tasks") or {}) if is_record(board["entries"][s], t)]
    if not rows:
        P.append("<p>None yet. The reigning records are the pinned baselines.</p>")
    else:
        cells = []
        for e, t in rows:
            v = e["envelope"]["verdicts"][t]
            entry_cell = f"<a href='{entry_href(e['submission_id'])}'>{esc(e['submission_id'])}</a>"
            if is_draft(e, t):
                entry_cell += " <span class='lvl draft'>draft</span>"
            cells.append([entry_cell, f"<a href='{task_href(t)}'>{esc(t)}</a>",
                          esc(row_version(e, t) or "-"), esc(regime_label(e['training_regime'])),
                          _pct(v.get("reduction_pooled")), str(attempts_of(e, t)),
                          "yes" if replaces_instance_specific(e, t) else "-"])
        P.append(board_table([("Entry", "Entry", ""), ("Task", "Task", ""), ("Task version", "Task version", ""),
                              ("Regime", "Regime", ""), ("Reduction, seeds A+B", "Reduction, seeds A+B", "num"),
                              ("Attempts", "Attempts", "num"),
                              ("Also instance-specific leader", "Also instance-specific leader", "")], cells,
                             "Significant records"))
    P.append(_close())
    return "\n".join(P)


def ledger_versions(row):
    """The task versions of a ledger row's claims, each once; they differ when only some tasks changed."""
    per = row.get("task_versions") or {}
    return ", ".join(dict.fromkeys(str(per.get(t) or row.get("task_version") or "-") for t in row.get("claims") or [])) \
        or str(row.get("task_version") or "-")


def attempts_left(board):
    """[(author, task, attempts left, free stopped claims left)] at the tasks' current versions, for each author with a
    claim there, counted as evaluator/official.py counts them before a run."""
    rows = []
    for task in categories.ranked(board["suite"]):
        version = categories.task_version(board["suite"], task)
        # One row per handle, whatever its capitals, in the spelling the ledger used first.
        handles = {}
        for a in board["attempts"]:
            if task in (a.get("claims") or []):
                for h in a.get("authors") or []:
                    handles.setdefault(str(h).strip().lower(), str(h).strip())
        for key, shown in handles.items():
            left = early_stop.MAX_ATTEMPTS - early_stop.attempts_used(board["attempts"], key, task, version)
            free = early_stop.free_stops_left(board["attempts"], key, task, version)
            if (left, free) != (early_stop.MAX_ATTEMPTS, early_stop.FREE_STOPS):
                rows.append((shown, task, max(0, left), free))
    return sorted(rows, key=lambda r: r[0].lower())


def attempts_page(board):
    P = _shell("Attempt ledger", "attempts.html", "Every official significant-record attempt and its outcome. Each "
               "author has at most three per task and task version, across both regimes.", board["status"], "")
    P.append("<main class=wrap id=main tabindex=-1>")
    if not board["attempts"]:
        P.append("<p>No attempts yet.</p>")
    else:
        def task_links(ts):
            return ", ".join(f"<a href='{task_href(t)}'>{esc(t)}</a>" if t in board["tasks"] else esc(t)
                             for t in ts or []) or "none"

        rows = []
        for a in board["attempts"]:
            sid = str(a.get("submission_id", ""))
            name = f"<a href='{entry_href(sid)}'>{esc(sid)}</a>" if sid in board["entries"] else esc(sid)
            label = " <span class='lvl draft'>draft</span>" if a.get("label") == "draft" else ""
            if not a.get("uses_attempt", True):
                label += " <span class=note>rerun after the freeze, uses no attempt</span>"
            if a.get("stopped_early"):
                label += f" <span class=note>stopped early: {task_links(a['stopped_early'])}</span>"
            rows.append([name + label, esc(ledger_versions(a)),
                         authors_compact([str(x) for x in a.get("authors") or []]), task_links(a.get("claims")),
                         esc(regime_label(str(a.get("training_regime", "")))), task_links(a.get("significant_records")),
                         run_link(a.get("run_url"))])
        P.append(board_table([("Entry", "Entry", ""), ("Task version", "Task version", ""), ("Authors", "Authors", ""),
                              ("Claimed", "Claimed", ""), ("Regime", "Regime", ""),
                              ("Significant records", "Significant records", ""), ("Run", "Run", "")], rows,
                             "Attempt ledger"))
        if any(a.get("stopped_early") for a in board["attempts"]):
            P.append("<p>An author's first three claims that stopped early, per task and task version, use no attempt. "
                     "Each later one uses one.</p>")
        if left := attempts_left(board):
            P.append("<h2 id=left>Attempts left</h2><p>On each ranked task at its current version. An author who is not "
                     f"listed for a task has all {early_stop.MAX_ATTEMPTS} attempts there. A free stop is a claim that "
                     "stopped early and used no attempt.</p>")
            P.append(board_table([("Author", "Author", ""), ("Task", "Task", ""),
                                  ("Attempts left", "Attempts left", "num"), ("Free stops left", "Free stops left", "num")],
                                 [[authors_compact([a]), task_links([t]), f"{n} of {early_stop.MAX_ATTEMPTS}",
                                   f"{f} of {early_stop.FREE_STOPS}"] for a, t, n, f in left], "Attempts left"))
    P.append(_close())
    return "\n".join(P)


FAQ = [
    ("What is a decoder, and what is the logical failure rate?",
     "An error-correcting code spreads a few logical qubits over many physical ones and measures parity checks "
     "on them, round after round. The checks whose outcome changes are the detection events. A decoder reads the "
     "detection events of one shot and predicts, for each logical observable, whether it was flipped. A shot fails "
     "when any of those predictions is wrong. The block logical failure rate (LFR) is the fraction of shots that "
     "fail, pooled over the X and Z memory bases. It is the only ranked number. Here a decoder is a "
     f"<code>sinter.Decoder</code> in pure Python (<a href='{REPO}/SUBMIT.md'>SUBMIT.md</a>)."),
    ("Which codes and noise levels are used?",
     "Every task is a memory experiment, and all but the color code's come from the QEC Challenge board "
     "(<a href='https://github.com/unitaryfoundation/qldpc-challenge'>qldpc-challenge</a>), read at a pinned "
     "commit, with as many rounds as the code distance. The qLDPC track, the flagship, has seven codes with "
     "different constructions, from a [[48,4,7]] generalized bicycle code to a [[130,14,6]] lifted-product code. "
     "Two of them, [[90,4,9]] and [[104,30,8]], are ranked in the 1x time category only. A [[37,1,7]] 2D color code "
     "has a track of its own. The [[49,1,7]] rotated surface code is a "
     "ranked reference. Its initial reigning record is EBP+PyMatching, matching with weights from extrinsic belief "
     "propagation, which failed 23.0% less often than BeliefMatching on 1,320,000 held-out shots. The noise is the board's uniform circuit-level recipe, rescaled to each task's physical error rate."),
    ("What are the time categories?",
     "A task can have two records: the most accurate decoder within 10&times; the time of serial BP+LSD-0 on the "
     "same shots, and the most accurate within 1&times;. The second has a name ending in <code>.1x</code>, with its "
     "own shot budget, reigning records and attempts. A fast decoder can enter both."),
    ("What is the difference between general and instance-specific?",
     "A <code>general</code> decoder works from the detector error model alone. An <code>instance_specific</code> "
     "decoder was tuned or trained on these tasks. Each submission declares one, and the two are ranked "
     "separately. The declaration is checked with a code review and public smoke checks on codes in no ranked task. A "
     "<code>general</code> record also replaces the instance-specific leader if it beats that leader under the "
     "same rule; an instance-specific record never replaces the general leader. Each official run also "
     "scores a <code>general</code> entry on codes drawn at random from a public pool of codes that are in no task. "
     "Its page shows the results, which are never ranked."),
    ("Can a decoder use compiled code?",
     "Only through the packages in the shared image. Entries are pure Python, and submitted native code and custom "
     "images are not accepted. Anyone can ask for a public compiled package to be added, and approved ones can join "
     f"the image (<a href='{REPO}/RULES.md'>RULES.md</a>, \"Compiled packages\")."),
    ("Why does a record need a significance test?", lambda rule:
     "Each entry is scored on its own fresh shots, and the LFR of a few hundred or a few thousand shots varies by "
     "chance. A lower point estimate is therefore not enough to replace the reigning record. A significant record "
     "must beat the reigning record in a paired test on the same shots (seed A), with the family-wise error held at "
     f"{rule.family_alpha:g} over the ranked tasks of its time category, cut the LFR by at least {rule.bar:.0%}, and then replicate on a second set of fresh "
     f"shots (seed B). <a href='rules.html'>Rules</a> gives the details."),
    ("What does the minimum detectable effect mean?", lambda rule:
     "It is the smallest true reduction in LFR that becomes a significant record with 80% probability under the "
     f"full rule. {small_cuts(rule)} It depends "
     "on the shot budget, which the time cap limits, and on how differently two decoders fail. It is for information "
     "and never changes a verdict. Where the cap cannot fit the full budget, the board states the reduction the "
     "frozen budget can detect."),
    ("What does DNF mean?",
     "Did not finish: the decoder did not decode every shot within the task's time cap. No partial run is ever "
     "scored. In the 10x category the cap is 10&times; the wall-clock of serial BP+LSD-0 on the task's shot budget, calibrated in the "
     "same job on the same CPU, so a slow runner does not count against you. A DNF becomes final only after one "
     "rerun on the same inputs on a fresh runner."),
    ("What can my decoder use?",
     "Pure Python, the packages in the pinned image (among them <code>stim</code>, <code>sinter</code>, "
     "<code>pymatching</code>, <code>ldpc</code>, <code>numpy</code>, <code>scipy</code>, <code>numba</code> and "
     "<code>relay-bp</code>), and optional weights of at most 10 MB as <code>.npz</code> or "
     "<code>.safetensors</code>. It runs on one CPU, with no network and a read-only file system. Custom images, "
     "native builds and GPUs are out of scope. It must give the same predictions for the same shots, "
     "whatever their order."),
    ("What happens after I open a pull request?",
     "The checks run without secrets: the trust-boundary checks, and a preflight that runs your decoder for a few "
     "shots on every task you list. When they pass, a maintainer starts the official run on your pull request's "
     "commit. Its result arrives as a separate pull request that adds your entry to the board. Do not push to "
     "your pull request after the official run starts: the result is bound to the evaluated commit."),
    ("How many attempts do I get?",
     "Each author has at most three official significant-record attempts per task, time category and task version, shared "
     "across both regimes, failed attempts included. Every attempt and its outcome is in the public "
     "<a href='attempts.html'>attempt ledger</a>. An entry that claims no record is listed without using an "
     "attempt. A claim stops early if the entry fails over 10% more often on its first shots than the "
     "reigning record is known to. Your first three stopped claims per task and task version use no attempt, and each "
     "later one uses one."),
    ("Can an AI agent help?",
     "Yes. Name the model in <code>provenance.agent_model</code> and the tool in "
     "<code>provenance.agent_harness</code>, never as an author; the authors are the people responsible. "
     f"<a href='{REPO}/AGENTS.md'>AGENTS.md</a> is the guide for an agent working on your behalf."),
    ("Are the results final?",
     "Yes, unless they are labelled draft. The suite is frozen, so its shot budgets, caps, baselines and "
     "significance rules no longer change, and a later change becomes a new version. A draft result was judged "
     "before the freeze of v0.1: it stays on the board as history, and a draft record never replaces a reigning record. "
     "A result judged under v0.1 keeps its verdict under v0.2. Two things can still show on a result: a note, if a "
     "weekly re-score of its archived shots does not match it, and a newer run, if the maintainers rerun the entry on "
     "purpose. The page then links the earlier run."),
]


# Where each question goes on the page, and the id that links to its answer: (topic, id). An id is a public
# address, so it never changes.
FAQ_TOPICS = {"concepts": "Concepts", "tasks": "Tasks", "submitting": "Submitting", "judging": "Judging"}
FAQ_PLACES = {
    "What is a decoder, and what is the logical failure rate?": ("concepts", "decoder-and-lfr"),
    "Which codes and noise levels are used?": ("tasks", "codes-and-noise"),
    "What are the time categories?": ("tasks", "time-categories"),  # asked from suite version 0.2
    "What is the difference between general and instance-specific?": ("concepts", "regimes"),
    "Can a decoder use compiled code?": ("submitting", "compiled-code"),
    "Why does a record need a significance test?": ("judging", "significance-test"),
    "What does the minimum detectable effect mean?": ("concepts", "minimum-detectable-effect"),
    "What does DNF mean?": ("judging", "dnf"),
    "What can my decoder use?": ("submitting", "what-a-decoder-can-use"),
    "What happens after I open a pull request?": ("submitting", "after-a-pull-request"),
    "How many attempts do I get?": ("judging", "attempts"),
    "Can an AI agent help?": ("submitting", "ai-agents"),
    "Are the results final?": ("judging", "final-results"),
}


def faq_page(board):
    P = _shell("FAQ", "faq.html", "Common questions about the decoders, the tasks and how entries are judged. "
               f"<a href='{REPO}/RULES.md'>RULES.md</a> is binding where they differ.", board["status"], "",
               description="How the Decoder Challenge evaluates, ranks and records quantum error-correction decoders.")
    P.append("<main class=wrap id=main tabindex=-1>")
    P.append("<p class=note>Topics: " + " &middot; ".join(
        f"<a href='#{topic}'>{title}</a>" for topic, title in FAQ_TOPICS.items())
        + ". The <a href='glossary.html'>glossary</a> defines each term in a sentence.</p>")
    terms = Terms(board)
    for topic, title in FAQ_TOPICS.items():
        P.append(f"<h2 id={topic}>{title}</h2>")
        for q, a in FAQ:
            if FAQ_PLACES[q][0] == topic:
                a = a(rule_in_force(board)) if callable(a) else a
                # The id is inside the <details>: a browser opens a closed one to reach a link's target inside it.
                P.append(f"<details class=faq><summary><h3>{esc(q)}</h3></summary><div id={FAQ_PLACES[q][1]}><p>{terms.link(a)}</p>"
                         f"<p class=note><a href='#{FAQ_PLACES[q][1]}'>Link to this answer</a></p></div></details>")
    P.append(_close())
    return "\n".join(P)


def glossary_page(board):
    P = _shell("Glossary", "glossary.html", "What the terms on this board mean, in a sentence or two each. "
               f"<a href='{REPO}/RULES.md'>RULES.md</a> is binding.", board["status"], "",
               description="The terms of the Decoder Challenge: block LFR, shards, regimes, the paired test and more.")
    P.append("<main class=wrap id=main tabindex=-1><dl class=glossary>")
    for key, name, tip, text in glossary(board):
        shown = "&epsilon;<sub>r</sub>" if key == "epsilon-r" else esc(name)
        P.append(f"<div id={key}><dt>{shown}</dt><dd>{esc(tip)} {text}</dd></div>")
    P.append("</dl>" + _close())
    return "\n".join(P)


def not_found_page(status):
    rel = SITE_URL + "/"
    P = _shell("Not found", None, "That page is not on the board.", status, rel)
    P.append(f"<main class=wrap id=main tabindex=-1><p><a href='{rel}index.html'>Back to the board</a></p>")
    P.append(_close(rel))
    return "\n".join(P)
