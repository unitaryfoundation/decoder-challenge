"""Machine-readable exports: leaderboard JSON and CSV, stats, feed, sitemap, robots and llms.txt.

The same set of exports as the synthesis board, with decoder fields.
"""

import csv
import email.utils
import io
import json
import re
from datetime import datetime, timezone
from xml.sax.saxutils import escape

from site_data import evidence_level, is_record, is_valid, known_answer_gate, result_label, time_multiple
from site_render import REPO_ROOT, SITE_NAME, SITE_URL


BASES = ("X", "Z")
# One fixed column list, so the CSV has the same header on an empty board as on a full one.
COLUMNS = ["task", "task_version", "label", "submission_id", "training_regime", "baseline", "valid",
           "significant_record", "evidence_level", "attempts", "dnf", "failures", "shots", "lfr", "ci95_low", "ci95_high", "cp_upper95",
           *[f"{b.lower()}_{k}" for b in BASES for k in ("failures", "shots")],
           *[f"gate_{b.lower()}_{g}" for b in BASES for g in ("no_flip", "flip")],
           "per_round_failure_rate", "memory_quop_proxy", "wall_seconds", "time_vs_serial_bplsd0",
           "shot_p50_seconds", "shot_p95_seconds", "shot_p99_seconds", "shot_max_seconds", "shot_timed_count", "shot_times_note",
           "peak_memory_bytes", "authors", "run_url"]


def _basis(tid):
    """'surface-memory.49-1-7-x-p0.002' -> 'X'."""
    parts = str(tid).split("-")
    return parts[-2].upper() if len(parts) >= 2 else ""


def _shot_times_summary(cl):
    st = cl.get("shot_times")
    if not isinstance(st, dict):
        return {
            "shot_p50_seconds": None, "shot_p95_seconds": None,
            "shot_p99_seconds": None, "shot_max_seconds": None,
            "shot_timed_count": None, "shot_times_note": None,
        }
    if st.get("missing"):
        return {
            "shot_p50_seconds": None, "shot_p95_seconds": None,
            "shot_p99_seconds": None, "shot_max_seconds": None,
            "shot_timed_count": None, "shot_times_note": str(st["missing"]),
        }
    shots = st.get("shots")
    count = sum(shots.values()) if isinstance(shots, dict) else shots if isinstance(shots, int) else None
    p99 = st.get("p99_seconds")
    note = "p99 omitted (fewer than 1,000 timed shots)" if p99 is None else None
    return {
        "shot_p50_seconds": st.get("p50_seconds"),
        "shot_p95_seconds": st.get("p95_seconds"),
        "shot_p99_seconds": p99,
        "shot_max_seconds": st.get("max_seconds"),
        "shot_timed_count": count,
        "shot_times_note": note,
    }


def _rescore_summary(e):
    rc = e.get("rescore")
    if not isinstance(rc, dict):
        return None
    out = {}
    for k in ("date", "run_url", "passed"):
        if k in rc:
            out[k] = rc[k]
    return out or None


def leaderboard_rows(board, *, include_rescore=False):
    rows = []
    default_label = "draft" if board["status"] != "frozen" else "official"
    for sid in board["order"]:
        e = board["entries"][sid]
        gate_bases = (known_answer_gate(e) or {}).get("bases") or {}
        rc = _rescore_summary(e) if include_rescore else None
        for task, r in sorted((e["envelope"].get("tasks") or {}).items()):
            cl = r["claimant"]
            po = cl.get("pooled") or {}
            d = r.get("derived") or {}
            ci = po.get("wilson95") or [None, None]
            per = {_basis(t): b for t, b in (cl.get("bases") or {}).items()}
            row = {
                "task": task,
                "task_version": (e["envelope"].get("task_versions") or {}).get(task) or e.get("task_version"),
                "label": result_label(e, task) or default_label,
                "submission_id": sid, "training_regime": e["training_regime"],
                "baseline": bool(e.get("baseline")), "valid": is_valid(e, task),
                "significant_record": is_record(e, task),
                "evidence_level": evidence_level(e, task),
                "attempts": (e.get("attempts") or {}).get(task, 0),
                "dnf": bool(cl.get("dnf")),
                "failures": po.get("failures"), "shots": po.get("shots"), "lfr": po.get("lfr"),
                "ci95_low": ci[0], "ci95_high": ci[1], "cp_upper95": po.get("cp_upper95"),
                "per_round_failure_rate": d.get("per_round_failure_rate"), "memory_quop_proxy": d.get("memory_quop_proxy"),
                "wall_seconds": cl.get("wall_seconds"), "time_vs_serial_bplsd0": None if cl.get("dnf") else time_multiple(r),  # a crash is not a fast decode
                **_shot_times_summary(cl),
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
            out = {c: row[c] for c in COLUMNS}
            if include_rescore and rc is not None:
                out["rescore"] = rc
            rows.append(out)
    return rows


def _bases_counts(d):
    out = {}
    for tid, b in sorted((d.get("bases") or {}).items()):
        key = _basis(tid) or tid
        out[key] = {"failures": b.get("failures"), "shots": b.get("shots")}
    return out


def reported_rows(board):
    """The reported-only tasks of every entry. Apart from the leaderboard's rows, so no reader ranks them."""
    rows = []
    for sid in board["order"]:
        e = board["entries"][sid]
        for name, r in sorted((e["envelope"].get("reported") or {}).items()):
            row = {"task": name, "submission_id": sid, "ranked": False, "missing": r.get("missing")}
            if not r.get("missing"):
                row.update(label=r.get("label"), p=r["p"], about=r.get("about"),
                           mismatched=bool(r.get("mismatched")), models=r.get("models"),
                           reference_id=r["decoders"]["reference"]["id"], paired=r.get("paired"))
                for role, d in (("entry", r["decoders"]["claimant"]), ("reference", r["decoders"]["reference"])):
                    row[role] = {"dnf": bool(d.get("dnf")), "wall_seconds": d.get("wall_seconds"),
                                 "cap_seconds": d.get("cap_seconds"),
                                 "peak_memory_bytes": d.get("peak_memory_bytes"),
                                 "bases": _bases_counts(d),
                                 **{k: (d.get("pooled") or {}).get(k) for k in ("failures", "shots", "lfr", "wilson95")}}
            rows.append(row)
    return rows


def held_out_rows(board):
    """The held-out code evaluations of every general entry. Reported only, never ranked."""
    rows = []
    for sid in board["order"]:
        e = board["entries"][sid]
        for code, r in sorted((e["envelope"].get("held_out") or {}).items()):
            row = {"code": code, "submission_id": sid, "ranked": False, "missing": r.get("missing"),
                   "run_url": e.get("run_url")}
            if not r.get("missing"):
                row.update(label=r.get("label"), p=r.get("p"), shots_per_basis=r.get("shots_per_basis"),
                           paired=r.get("paired"))
                for role, d in (("entry", (r.get("decoders") or {}).get("claimant") or {}),
                                ("reference", (r.get("decoders") or {}).get("reference") or {})):
                    row[role] = {"dnf": bool(d.get("dnf")), "wall_seconds": d.get("wall_seconds"),
                                 **{k: (d.get("pooled") or {}).get(k) for k in ("failures", "shots", "lfr", "wilson95")}}
            rows.append(row)
    return rows


def leaderboard_json(board):
    return json.dumps({"challenge": SITE_NAME, "suite_version": board["suite"]["version"], "status": board["status"],
                       "draft": board["status"] != "frozen", "leaders": board["leaders"],
                       "entries": leaderboard_rows(board, include_rescore=True),
                       "reported_only": reported_rows(board),
                       "held_out": held_out_rows(board)}, indent=1, sort_keys=True) + "\n"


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


def badge_json(board, sid):
    """A shields.io endpoint badge JSON for one board entry."""
    e = board["entries"][sid]
    tasks = sorted((e["envelope"].get("tasks") or {}).keys())
    records = [t for t in tasks if is_record(e, t)]
    draft = any(result_label(e, t) == "draft" for t in tasks) or board["status"] != "frozen"
    if e.get("baseline"):
        msg = f"baseline ({len(tasks)} task{'s' if len(tasks) != 1 else ''})"
        color = "blue"
    elif records:
        msg = f"{len(records)} significant record{'s' if len(records) != 1 else ''}"
        color = "brightgreen"
    elif any(is_valid(e, t) for t in tasks):
        msg = f"valid ({len(tasks)} task{'s' if len(tasks) != 1 else ''})"
        color = "informational"
    else:
        msg = "invalid"
        color = "lightgrey"
    if draft:
        msg += " (draft)"
    return json.dumps({"schemaVersion": 1, "label": "decoder-challenge", "message": msg, "color": color},
                      indent=1, sort_keys=True) + "\n"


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


def _rfc2822_date(day):
    if not day:
        return None
    try:
        dt = datetime.strptime(str(day)[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
        return email.utils.format_datetime(dt)
    except ValueError:
        return None


def feed_xml(board):
    items = []
    for sid in reversed(board["order"][-50:]):
        e = board["entries"][sid]
        tasks = sorted((e["envelope"].get("tasks") or {}).keys())
        ver = e.get("task_version") or board["suite"]["version"]
        kind = "baseline" if e.get("baseline") else "entry"
        records = [t for t in tasks if is_record(e, t)]
        parts = [f"{kind}, suite {ver}"]
        if tasks:
            task_bits = []
            env_tasks = e["envelope"].get("tasks") or {}
            for t in tasks[:4]:
                lfr = (((env_tasks.get(t) or {}).get("claimant") or {}).get("pooled") or {}).get("lfr")
                task_bits.append(f"{t} ({lfr * 100:.2f}%)" if isinstance(lfr, (int, float)) else t)
            parts.append("tasks: " + ", ".join(task_bits) + ("…" if len(tasks) > 4 else ""))
        if records:
            parts.append(f"{len(records)} significant record{'s' if len(records) != 1 else ''}")
        if any(result_label(e, t) == "draft" for t in tasks) or board["status"] != "frozen":
            parts.append("draft")
        desc = "; ".join(parts)
        url = f"{SITE_URL}/entries/{sid}.html"
        guid_key = e.get("run_url") or e.get("result_date") or ver
        guid = f"{url}#{guid_key}"
        pub = _rfc2822_date(e.get("result_date") or board.get("updated"))
        pub_tag = f"<pubDate>{escape(pub)}</pubDate>" if pub else ""
        items.append(f"<item><title>{escape(sid)}</title><link>{escape(url)}</link>"
                     f"<guid isPermaLink=\"false\">{escape(guid)}</guid>"
                     f"<description>{escape(desc)}</description>{pub_tag}</item>")
    return ('<?xml version="1.0" encoding="utf-8"?><rss version="2.0"><channel>'
            f"<title>{SITE_NAME}</title><link>{SITE_URL}/</link><description>New official results</description>"
            + "".join(items) + "</channel></rss>\n")


def page_dates(board):
    """{page: the day of the last result it shows}, for the pages whose content follows the results."""
    dates = {f"entries/{sid}.html": e.get("result_date") for sid, e in board["entries"].items()}
    dates.update(dict.fromkeys(("index.html", "significant-records.html", "compare.html", "attempts.html"), board["updated"]))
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
             f"- Leaderboard data: {SITE_URL}/leaderboard.json (includes `reported_only` and `held_out`) and {SITE_URL}/leaderboard.csv (ranked table)",
             f"- RSS feed: {SITE_URL}/feed.xml",
             f"- Per-entry badge JSON (shields.io endpoint): {SITE_URL}/badges/<submission_id>.json",
             f"- Entries of one task side by side: {SITE_URL}/compare.html",
             f"- Rules: {SITE_URL}/rules.html",
             f"- Fieldnotes: {SITE_URL}/fieldnotes.html",
             f"- Source and submissions: {REPO_ROOT}", "", "## Tasks", ""]
    lines += [f"- {t}: {SITE_URL}/tasks/{t}.html" for t in board["tasks"]]
    return "\n".join(lines) + "\n"
