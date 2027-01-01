"""Machine-readable exports: leaderboard JSON and CSV, stats, feed, sitemap, robots and llms.txt.

The same set of exports as the synthesis board, with decoder fields.
"""

import csv
import io
import json
import re
from xml.sax.saxutils import escape

from site_data import is_record, is_valid, known_answer_gate, result_label, time_multiple
from site_render import REPO_ROOT, SITE_NAME, SITE_URL


BASES = ("X", "Z")
# One fixed column list, so the CSV has the same header on an empty board as on a full one.
COLUMNS = ["task", "task_version", "label", "submission_id", "training_regime", "baseline", "valid",
           "significant_record", "attempts", "dnf", "failures", "shots", "lfr", "ci95_low", "ci95_high", "cp_upper95",
           *[f"{b.lower()}_{k}" for b in BASES for k in ("failures", "shots")],
           *[f"gate_{b.lower()}_{g}" for b in BASES for g in ("no_flip", "flip")],
           "per_round_failure_rate", "memory_quop_proxy", "wall_seconds", "time_vs_serial_bplsd0",
           "peak_memory_bytes", "authors", "run_url"]


def _basis(tid):
    """'surface-memory.49-1-7-x-p0.002' -> 'X'."""
    parts = str(tid).split("-")
    return parts[-2].upper() if len(parts) >= 2 else ""


def leaderboard_rows(board):
    rows = []
    default_label = "draft" if board["status"] != "frozen" else "official"
    for sid in board["order"]:
        e = board["entries"][sid]
        gate_bases = (known_answer_gate(e) or {}).get("bases") or {}
        for task, r in sorted((e["envelope"].get("tasks") or {}).items()):
            cl = r["claimant"]
            po = cl.get("pooled") or {}
            d = r.get("derived") or {}
            ci = po.get("wilson95") or [None, None]
            per = {_basis(t): b for t, b in (cl.get("bases") or {}).items()}
            row = {
                "task": task, "task_version": e.get("task_version"),
                "label": result_label(e, task) or default_label,
                "submission_id": sid, "training_regime": e["training_regime"],
                "baseline": bool(e.get("baseline")), "valid": is_valid(e, task),
                "significant_record": is_record(e, task), "attempts": (e.get("attempts") or {}).get(task, 0),
                "dnf": bool(cl.get("dnf")),
                "failures": po.get("failures"), "shots": po.get("shots"), "lfr": po.get("lfr"),
                "ci95_low": ci[0], "ci95_high": ci[1], "cp_upper95": po.get("cp_upper95"),
                "per_round_failure_rate": d.get("per_round_failure_rate"), "memory_quop_proxy": d.get("memory_quop_proxy"),
                "wall_seconds": cl.get("wall_seconds"), "time_vs_serial_bplsd0": None if cl.get("dnf") else time_multiple(r),  # a crash is not a fast decode
                "peak_memory_bytes": cl.get("peak_memory_bytes"),
                "authors": [str(a) for a in e.get("authors", [])],
                # A task an attempt's fresh seed pair settled links that run, not the first.
                "run_url": (e["envelope"].get("task_runs") or {}).get(task) or e.get("run_url"),
            }
            for b in BASES:
                for k in ("failures", "shots"):
                    row[f"{b.lower()}_{k}"] = (per.get(b) or {}).get(k)
                frac = (gate_bases.get(b.lower()) or {}).get("fraction_correct") or {}
                for g in ("no_flip", "flip"):
                    row[f"gate_{b.lower()}_{g}"] = frac.get(g)
            rows.append({c: row[c] for c in COLUMNS})
    return rows


def reported_rows(board):
    """The reported-only tasks of every entry. Apart from the leaderboard's rows, so no reader ranks them."""
    rows = []
    for sid in board["order"]:
        e = board["entries"][sid]
        for name, r in sorted((e["envelope"].get("reported") or {}).items()):
            row = {"task": name, "submission_id": sid, "ranked": False, "missing": r.get("missing")}
            if not r.get("missing"):
                row.update(label=r.get("label"), p=r["p"], mismatched=bool(r.get("mismatched")), models=r.get("models"),
                           reference_id=r["decoders"]["reference"]["id"], paired=r.get("paired"))
                for role, d in (("entry", r["decoders"]["claimant"]), ("reference", r["decoders"]["reference"])):
                    row[role] = {"dnf": bool(d.get("dnf")), "wall_seconds": d.get("wall_seconds"),
                                 **{k: (d.get("pooled") or {}).get(k) for k in ("failures", "shots", "lfr", "wilson95")}}
            rows.append(row)
    return rows


def leaderboard_json(board):
    return json.dumps({"challenge": SITE_NAME, "suite_version": board["suite"]["version"], "status": board["status"],
                       "draft": board["status"] != "frozen", "leaders": board["leaders"],
                       "entries": leaderboard_rows(board), "reported_only": reported_rows(board)}, indent=1, sort_keys=True) + "\n"


_FORMULA_TRIGGERS = "=+-@\t\r"
# The GitHub @handle form that verify/attribution.py accepts for an author.
_HANDLE = re.compile(r"@[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}")


def leaderboard_csv(board):
    rows = leaderboard_rows(board)
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n")
    w.writeheader()
    for r in rows:
        r = dict(r)
        r["authors"] = " ".join(r.get("authors", []))
        # A leading =, +, - or @ would be read as a formula by a spreadsheet.
        # Author handles always start with @, so an authors cell made only of
        # well-formed GitHub @handles (letters, digits and single hyphens, no
        # parentheses or operators) is left as written; any other value in it
        # is guarded like every other column.
        for k, v in r.items():
            if not isinstance(v, str) or not v[:1] or v[0] not in _FORMULA_TRIGGERS:
                continue
            if k == "authors" and all(_HANDLE.fullmatch(a) for a in v.split(" ")):
                continue
            r[k] = "'" + v
        w.writerow(r)
    return buf.getvalue()


def stats_json(board):
    from site_data import categories

    subs = [e for e in board["entries"].values() if not e.get("baseline")]
    ranked_n = len(board["tasks"])
    base_n = len(categories.tasks_of(board["tasks"]))
    return json.dumps({
        "tasks": ranked_n,
        "ranked_tasks": ranked_n,
        "base_tasks": base_n,
        "baselines": sum(1 for e in board["entries"].values() if e.get("baseline")),
        "submissions": len(subs),
        "attempts": len(board["attempts"]),
        "significant_records": sum(1 for e in subs for t in (e["envelope"].get("tasks") or {}) if is_record(e, t)),
        "draft": board["status"] != "frozen",
    }, indent=1, sort_keys=True) + "\n"


def dataset_json(board):
    """The board as a schema.org Dataset, which dataset search engines read from the home page."""
    return {
        "@context": "https://schema.org", "@type": "Dataset", "name": f"{SITE_NAME} leaderboard",
        "description": "Results of quantum error-correction decoders on fresh shots of pinned memory "
                       "experiments: block logical failure rates with 95% intervals, decoding times and peak memory.",
        "url": f"{SITE_URL}/", "version": board["suite"]["version"],
        "license": "https://www.apache.org/licenses/LICENSE-2.0", "isAccessibleForFree": True,
        "creator": {"@type": "Organization", "name": "Unitary Foundation", "url": "https://unitary.foundation"},
        "citation": f"Unitary Foundation, Decoder Challenge: an automatically evaluated leaderboard for quantum "
                    f"error-correction decoders, {SITE_URL}/",
        "variableMeasured": ["block logical failure rate", "failure rate per round",
                             "decoding time relative to serial BP+LSD-0", "peak memory"],
        "distribution": [
            {"@type": "DataDownload", "encodingFormat": "application/json", "contentUrl": f"{SITE_URL}/leaderboard.json"},
            {"@type": "DataDownload", "encodingFormat": "text/csv", "contentUrl": f"{SITE_URL}/leaderboard.csv"}],
        **({"dateModified": board["updated"]} if board["updated"] else {}),
    }


def bibtex(board, sid):
    """A BibTeX entry for one board entry. Authors are GitHub handles, which is all a submission declares."""
    e = board["entries"][sid]

    def plain(s):  # nothing a submission writes can close a field or start a TeX command
        return re.sub(r"[^A-Za-z0-9 .,'-]", "", str(s)).strip()

    authors = " and ".join("{" + a + "}" for a in map(plain, e.get("authors", [])) if a) or "{Unitary Foundation}"
    labels = {result_label(e, t) for t in (e["envelope"].get("tasks") or {})}
    label = "Draft" if board["status"] != "frozen" or "draft" in labels else "Official"
    day = e.get("result_date")
    fields = [("author", authors), ("title", "{" + plain(sid) + ": an entry of the Decoder Challenge}"),
              *([("year", "{" + day[:4] + "}")] if day else []),
              ("url", "{" + f"{SITE_URL}/entries/{sid}.html" + "}"),
              ("note", "{" + f"{label} result under suite {plain(e.get('task_version') or board['suite']['version'])}"
               + (f", {day}" if day else "") + ". Authors are given by GitHub handle.}")]
    fields[0] = ("author", "{" + authors + "}")
    return f"@misc{{decoder-challenge-{plain(sid)},\n" + "".join(f"  {k} = {v},\n" for k, v in fields) + "}"


def feed_xml(board):
    items = []
    for sid in reversed(board["order"][-50:]):
        items.append(f"<item><title>{escape(sid)}</title><link>{SITE_URL}/entries/{escape(sid)}.html</link>"
                     f"<guid>{SITE_URL}/entries/{escape(sid)}.html</guid></item>")
    return ('<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel>'
            f"<title>{SITE_NAME}</title><link>{SITE_URL}/</link><description>New official results</description>"
            + "".join(items) + "</channel></rss>\n")


def page_dates(board):
    """{page: the day of the last result it shows}, for the pages whose content follows the results."""
    dates = {f"entries/{sid}.html": e.get("result_date") for sid, e in board["entries"].items()}
    dates.update(dict.fromkeys(("index.html", "significant-records.html", "attempts.html"), board["updated"]))
    for task in board["tasks"]:
        dates[f"tasks/{task}.html"] = max((e["result_date"] for e in board["entries"].values() if e.get("result_date")
                                           and task in (e["envelope"].get("tasks") or {})), default=None)
    return {p: d for p, d in dates.items() if d}


def sitemap_xml(paths, dates):
    urls = "".join(f"<url><loc>{SITE_URL}/{escape(p)}</loc>"
                   + (f"<lastmod>{dates[p]}</lastmod>" if p in dates else "") + "</url>" for p in sorted(paths))
    return ('<?xml version="1.0" encoding="utf-8"?>'
            f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>\n')


def robots_txt():
    return f"User-agent: *\nAllow: /\nSitemap: {SITE_URL}/sitemap.xml\n"


def llms_txt(board):
    lines = [f"# {SITE_NAME}", "",
             "> Quantum error-correction decoders, run in an isolated container on fresh shots of pinned memory "
             "experiments and ranked by block logical failure rate, pooled over both memory bases.", "",
             f"- Leaderboard data: {SITE_URL}/leaderboard.json and {SITE_URL}/leaderboard.csv",
             f"- Rules: {SITE_URL}/rules.html",
             f"- Fieldnotes: {SITE_URL}/fieldnotes.html",
             f"- Source and submissions: {REPO_ROOT}", "", "## Tasks", ""]
    lines += [f"- {t}: {SITE_URL}/tasks/{t}.html" for t in board["tasks"]]
    return "\n".join(lines) + "\n"
