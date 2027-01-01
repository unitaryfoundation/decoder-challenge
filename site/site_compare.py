"""The comparison page: the valid entries of one task side by side, and which decoders ran on the same shots.

One page holds every task, so its size follows the number of results and no pair of entries needs a page of its own.
It has no script: a checkbox per entry shows or hides that entry's rows, and the stylesheet does it. It ranks
nothing. Entries are in the order their results reached main, and failure counts stand next to each other only for
decoders that ran on the same shots.
"""

from site_charts import interval_scale
from site_data import REGIMES, basis_rates, categories, compared_entries, leader, same_shots, task_result, task_title, time_multiple
from site_pages import (_close, _seconds, _shell, board_table, category_label, chips, drawn_interval, entry_href, esc, interval, lfr_pct, more,
                        regime_label, row_version, strip_cell, task_href, times)

SAME_COLS = [("Entry", "Entry", ""), ("Other decoder", "Other decoder", ""), ("Shots", "Shots", "num"),
             ("Entry<br>failures", "Entry failures", "num"), ("Other<br>failures", "Other failures", "num"),
             ("Only entry<br>right", "Only entry right", "num"), ("Only other<br>right", "Only other right", "num")]


def _columns(bases):
    return [("Entry", "Entry", ""), ("Level", "Level", ""), ("Block LFR<br>95% interval", "Block LFR, 95% interval", "num"),
            ("Interval, drawn", "Interval, drawn", "strips"), ("Failures / shots", "Failures / shots", "num"),
            *((f"{b} LFR<br>95% interval", f"{b} LFR, 95% interval", "num") for b in bases),
            ("Time", "Time", "num"), ("One shot<br>p50, p95", "One shot, p50 and p95", "num"), ("Peak<br>MB", "Peak MB", "num")]


def _rate(po):
    return f"{lfr_pct(po['lfr'])}<br><span class=note>{interval(po)}</span>" if po else "-"


def _one_shot(cl):
    st = cl.get("shot_times") or {}
    if "p50_seconds" not in st or "p95_seconds" not in st:
        return "-"
    return f"{_seconds(st['p50_seconds'])}<br><span class=note>{_seconds(st['p95_seconds'])}</span>"


def _name(board, sid):
    return f"<a href='{entry_href(sid)}'>{esc(sid)}</a>" if sid in board["entries"] else f"<code>{esc(sid)}</code>"


def _entry_row(board, e, task, bases, scale, holds):
    r = task_result(e, task)
    cl, by_basis = r["claimant"], basis_rates(r)
    mult = time_multiple(r)
    po, shards = cl["pooled"], len(cl.get("shards") or [])
    about = regime_label(e["training_regime"]) + (f", reigning record ({holds})" if holds else "")
    return [f"{_name(board, e['submission_id'])}<br><span class=note>{about}</span>", chips(e, task), _rate(po),
            strip_cell(po, None, scale), f"{po['failures']:,} / <wbr>{po['shots']:,}"
            + (f"<br><span class=note>{shards} shard{'s' if shards != 1 else ''}</span>" if shards else ""),
            *(_rate(by_basis.get(b)) for b in bases), "-" if mult is None else times(mult), _one_shot(cl),
            "-" if not cl.get("peak_memory_bytes") else f"{cl['peak_memory_bytes'] / 2**20:,.0f}"]


def _same_row(board, row):
    (own, other), pair = row["failures"], row["paired"]
    return [_name(board, row["entry"]), _name(board, row["other"]), f"{row['shots']:,}", f"{own:,}", f"{other:,}",
            *(f"{x:,}" for x in pair or ()), *(() if pair else ("-", "-"))]


def _section(board, task, entries, number):
    """One task: the checkboxes, the table of its entries, and the comparisons on the same shots."""
    t = board["tasks"][task]
    current = t["version"].split("-")[0]
    recent = [e for e in entries if row_version(e, task) in (None, current)]
    shown = recent if len(recent) > 1 else entries  # earlier versions start hidden when there is enough without them
    place = {e["submission_id"]: i for i, e in enumerate(entries)}
    holders = {}
    for regime in REGIMES:
        holders.setdefault((leader(board, task, regime)[0] or {}).get("id"), []).append(regime_label(regime))
    bases = sorted({b for e in entries for b in basis_rates(task_result(e, task))})
    scale = interval_scale([drawn_interval(task_result(e, task)["claimant"]["pooled"]) for e in entries])
    boxes = "".join(f"<label><input type=checkbox id=pick-{number}-{i} class=p{i}{' checked' if e in shown else ''}>"
                    f"<span>{esc(e['submission_id'])}</span></label>" for i, e in enumerate(entries))
    title = f"{task_title(t)}{category_label(board, task)}"
    P = [f"<section class=compare><h2 id='{esc(task)}'><a href='{task_href(task)}'>{esc(title)}</a></h2>"
         f"<fieldset class=picks><legend>Entries to show</legend>{boxes}</fieldset>",
         board_table(_columns(bases), [_entry_row(board, e, task, bases, scale, " and ".join(holders.get(e["submission_id"], [])))
                                       for e in entries], f"Entries on {title}", row_classes=[f"r{i}" for i in range(len(entries))])]
    same = same_shots(board, task, entries)
    P.append("<h3>Decoded on the same shots</h3>")
    if same:
        P.append("<p class=note>In each row, both decoders ran on exactly the same shots, those of the entry's seed A, so "
                 "their failures can be compared directly. The other decoder is the reigning record of that day, or an entry of "
                 "the same run. The last two columns count the shots that only one of the two got right, where they are "
                 "published, which is for claimed records.</p>"
                 + board_table(SAME_COLS, [_same_row(board, row) for row in same], f"Same shots on {title}",
                               row_classes=[f"r{place[row['entry']]}" for row in same]))
    else:
        P.append("<p class=note>None of these entries shares its shots with another decoder.</p>")
    return "".join(P) + "</section>"


def compare_page(board):
    found = {task: compared_entries(board, task) for task in board["tasks"]}
    several = {task: entries for task, entries in found.items() if len(entries) > 1}
    P = _shell("Compare entries", "compare.html", "The valid entries of one task side by side. This page ranks nothing.",
               board["status"], "", description="Compare decoders on one task of the Decoder Challenge: failure rates with "
               "95% intervals, decoding times, memory, and failure counts on the same shots.")
    P.append("<main class=wrap id=main tabindex=-1>")
    if not several:
        P.append("<p>No task has two valid entries yet, so there is nothing to compare.</p>" + _close())
        return "\n".join(P)
    # One rule per entry, each on its own: a browser without :has() drops them and shows every row.
    widest = max(map(len, several.values()))
    P.append("<style>" + "".join(f".compare:has(.p{i}:not(:checked)) .r{i}{{display:none}}" for i in range(widest)) + "</style>")
    P.append("<p><b>Different shots, unless a table says otherwise.</b> Each entry is measured on fresh shots of its own. "
             "So a lower rate here is not a win, least of all where two intervals overlap. Failure counts are set against each "
             "other only under &ldquo;Decoded on the same shots&rdquo;, and only a claimed record's paired test decides who holds "
             "the record.</p>"
             + more("How to read the tables", "Entries are in the order their results reached the board, which is not a ranking. "
                    "The drawn intervals of one table share a logarithmic scale. Time is a multiple of serial BP+LSD-0's in the "
                    "same job, because seconds from different jobs cannot be compared. The times of one shot are self-reported. Time and memory are reported, "
                    "never ranked.")
             + "<ul class=points>" + "".join(
                 f"<li><a href='#{esc(task)}'>{esc(task_title(board['tasks'][task]) + category_label(board, task))}</a>: "
                 f"{len(entries)} entries</li>" for task, entries in several.items()) + "</ul>"
             + (f"<p class=note>{'The other tasks have' if len(found) - len(several) > 1 else 'One more task has'} fewer than two "
                "valid entries.</p>" if len(several) < len(found) else "")
             + ("<p class=note>The 10x and 1x time categories are separate: each has its own shots, time limit and record.</p>"
                if len(categories.families(board["tasks"])) > 1 else ""))
    P += [_section(board, task, entries, n) for n, (task, entries) in enumerate(several.items())]
    P.append(_close())
    return "\n".join(P)
