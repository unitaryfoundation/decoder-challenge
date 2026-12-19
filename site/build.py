"""Build the Decoder Challenge board into a directory of static pages.

    python site/build.py --out build/site

Reads board/results/*.json (one official result envelope per submission),
board/leaders.json (the reigning records) and board/attempts.json (the
public attempt ledger). The site is never committed: site.yml rebuilds it
from main and deploys it to GitHub Pages. Standard library only.

What the board shows, per track and task, with `general` and
`instance_specific` ranked separately:

- the reigning record, and the significant records that made it;
- every valid entry, by pooled block LFR, with raw counts, a 95% Wilson
  interval (a one-sided Clopper–Pearson bound at zero failures) and both
  bases' rates;
- reported, never ranked: wall-clock and peak memory measured by the
  evaluator, and the per-round failure rate and memory quop proxy with their
  assumptions, the proxy against the 10^6 MegaQuOp mark;
- the attempt count next to every significant record.

A point estimate on its own fresh seed does not rank one entry above another
with confidence; the order of the valid-entry table is by estimate only and
says so. Until the suite is frozen, every page is labelled draft.
"""

import argparse
import html
import json
import pathlib
import shutil

ROOT = pathlib.Path(__file__).resolve().parent.parent
REPO = "https://github.com/unitaryfoundation/decoder-challenge"
MEGAQUOP = 1e6
REGIMES = ("general", "instance_specific")

CSS = """
:root { --fg: #1c1c1c; --muted: #5d5d5d; --line: #dcdcdc; --accent: #0b5cad; --bg: #fff; --warn: #8a5300; }
@media (prefers-color-scheme: dark) { :root { --fg: #e8e8e8; --muted: #a8a8a8; --line: #3a3a3a; --accent: #6eb0f0;
  --bg: #161616; --warn: #f0b860; } }
body { font: 16px/1.5 system-ui, sans-serif; color: var(--fg); background: var(--bg); max-width: 72rem;
  margin: 0 auto; padding: 1rem 1.25rem 4rem; }
a { color: var(--accent); }
nav a { margin-right: 1rem; }
h1 { font-size: 1.6rem; margin: 1rem 0 .25rem; }
h2 { font-size: 1.25rem; margin-top: 2rem; border-bottom: 1px solid var(--line); }
h3 { font-size: 1.05rem; margin-top: 1.5rem; }
.banner { border: 1px solid var(--warn); color: var(--warn); padding: .5rem .75rem; margin: 1rem 0; }
.muted { color: var(--muted); }
table { border-collapse: collapse; width: 100%; font-size: .92rem; margin: .5rem 0 1rem; }
th, td { border-bottom: 1px solid var(--line); padding: .35rem .5rem; text-align: left; vertical-align: top; }
td.n, th.n { text-align: right; font-variant-numeric: tabular-nums; }
.badge { display: inline-block; font-size: .78rem; border: 1px solid var(--accent); color: var(--accent);
  border-radius: 3px; padding: 0 .3rem; margin-left: .3rem; }
"""


def esc(x):
    return html.escape(str(x))


def load(root):
    board = root / "board"
    suite = json.loads((root / "suite" / "suite.json").read_text())
    results = [json.loads(p.read_text()) for p in sorted((board / "results").glob("*.json"))] \
        if (board / "results").exists() else []
    leaders = json.loads((board / "leaders.json").read_text())["leaders"]
    attempts = json.loads((board / "attempts.json").read_text())["attempts"] if (board / "attempts.json").exists() else []
    tasks = []
    for t in suite["tasks"]:
        name = t["id"].rsplit("-", 2)[0]
        if t["role"] in ("scored", "reference") and name not in [x["name"] for x in tasks]:
            tasks.append({"name": name, "track": t["track"], "code": t["code"], "p": t["p"], "role": t["role"]})
    return {"suite": suite, "results": results, "leaders": leaders, "attempts": attempts, "tasks": tasks}


def fmt_rate(x):
    return "—" if x is None else f"{x:.3e}"


def fmt_int(x):
    return "—" if x is None else f"{x:,}"


def rows_for(board, task, regime):
    """Valid entries on one task and regime: (entry, task result), best estimate first."""
    out = []
    for r in board["results"]:
        if r["training_regime"] != regime:
            continue
        env = r["envelope"]
        e = env.get("tasks", {}).get(task)
        if not e or not env.get("valid_tasks", {}).get(task):
            continue
        out.append((r, e))
    return sorted(out, key=lambda re: re[1]["claimant"]["pooled"]["lfr"])


def attempts_of(board, sid):
    return sum(1 for a in board["attempts"] if a["submission_id"] == sid)


def entry_row(board, r, e, task):
    cl = e["claimant"]
    po = cl["pooled"]
    lo, hi = po["wilson95"]
    interval = f"≤ {fmt_rate(po['cp_upper95'])}" if po["failures"] == 0 else f"{fmt_rate(lo)} – {fmt_rate(hi)}"
    bases = []
    for tid, b in sorted(cl["bases"].items()):
        basis = tid.split("-")[-2].upper()
        bases.append(f"{basis} {fmt_rate(b['failures'] / b['shots'])}")
    v = r["envelope"].get("verdicts", {}).get(task, {})
    badge = ""
    if v.get("significant_record"):
        badge = f'<span class="badge">significant record · {attempts_of(board, r["submission_id"])} attempt(s)</span>'
    if r.get("baseline"):
        badge += '<span class="badge">baseline</span>'
    d = e.get("derived") or {}
    q = d.get("memory_quop_proxy")
    mem = cl.get("peak_memory_bytes")
    wall = "—" if cl.get("wall_seconds") is None else f"{cl['wall_seconds']:,.0f}"
    return (f"<tr><td><a href=\"{REPO}/tree/main/submissions/{esc(r['submission_id'])}\">{esc(r['submission_id'])}</a>{badge}"
            f"<br><span class=\"muted\">{esc(', '.join(r['authors']))}</span></td>"
            f"<td class=\"n\">{fmt_rate(po['lfr'])}</td><td class=\"n\">{interval}</td>"
            f"<td class=\"n\">{fmt_int(po['failures'])} / {fmt_int(po['shots'])}</td>"
            f"<td>{'<br>'.join(bases)}</td>"
            f"<td class=\"n\">{fmt_rate(d.get('per_round_failure_rate'))}</td>"
            f"<td class=\"n\">{'—' if q is None else f'{q:,.0f}'}"
            f"{'' if q is None else f'<br><span class=muted>{q / MEGAQUOP:.1e} of 10⁶</span>'}</td>"
            f"<td class=\"n\">{wall}</td>"
            f"<td class=\"n\">{'—' if not mem else f'{mem / 2**20:,.0f}'}</td>"
            f"<td><a href=\"{esc(r['run_url'])}\">run</a></td></tr>")


HEAD = ("<tr><th>Entry</th><th class=n>Block LFR (pooled)</th><th class=n>95% interval</th>"
        "<th class=n>Failures / shots</th><th>Per basis</th><th class=n>ε<sub>r</sub> per round</th>"
        "<th class=n>Q proxy</th><th class=n>Wall s</th><th class=n>Peak MB</th><th></th></tr>")


def leader_line(board, task, regime):
    lead = board["leaders"].get(f"{task}|{regime}") or board["leaders"].get(f"{task}|initial")
    if not lead:
        return "<p class=muted>No reigning record yet.</p>"
    initial = f"{task}|{regime}" not in board["leaders"]
    return (f"<p>Reigning record: <strong>{esc(lead['id'])}</strong>"
            f"{' (the best pinned baseline; provisional until freeze)' if initial else ''}.</p>")


def page(board, title, body):
    draft = not board["suite"].get("frozen")
    banner = ('<div class="banner"><strong>Draft.</strong> The suite is not frozen: shot budgets, caps and the '
              'baselines\' iteration count are still being measured, and no result here is authoritative.</div>'
              if draft else "")
    nav = ('<nav><a href="index.html">Board</a><a href="significant-records.html">Significant records</a>'
           f'<a href="attempts.html">Attempt ledger</a><a href="{REPO}/blob/main/RULES.md">Rules</a>'
           f'<a href="{REPO}">Repository</a></nav>')
    return (f"<!doctype html><html lang=en><head><meta charset=utf-8><meta name=viewport content=\"width=device-width\">"
            f"<title>{esc(title)} · Decoder Challenge</title><link rel=stylesheet href=style.css></head>"
            f"<body>{nav}<h1>{esc(title)}</h1>{banner}{body}</body></html>\n")


def board_page(board):
    parts = ["<p>Decoders for quantum error correction, run in an isolated container on fresh shots of pinned memory "
             "experiments and ranked by block logical failure rate, pooled over both memory bases. "
             f"See the <a href=\"{REPO}/blob/main/RULES.md\">rules</a>.</p>",
             "<p class=muted>Within a table, entries are ordered by their point estimate, each on its own fresh shots. "
             "Only a significant record, judged by a paired test on shared shots, replaces the reigning record. "
             "ε<sub>r</sub> = 1 − (1 − P<sub>B</sub>)<sup>1/R</sup> over R = d rounds and Q = k / ε<sub>r</sub> "
             "are reported, never ranked, and assume independent rounds.</p>"]
    for track in ("qldpc-memory", "surface-memory"):
        parts.append(f"<h2>{esc(track)}</h2>")
        for t in [x for x in board["tasks"] if x["track"] == track]:
            k = t["code"].split("-")
            parts.append(f"<h3>[[{k[0]},{k[1]},{k[2]}]] at p = {t['p']} "
                         f"<span class=muted>({esc(t['name'])}{', reference' if t['role'] == 'reference' else ''})</span></h3>")
            for regime in REGIMES:
                rows = rows_for(board, t["name"], regime)
                parts.append(f"<p><strong>{regime.replace('_', '-')}</strong></p>{leader_line(board, t['name'], regime)}")
                if rows:
                    parts.append("<table>" + HEAD + "".join(entry_row(board, r, e, t["name"]) for r, e in rows) + "</table>")
                else:
                    parts.append("<p class=muted>No valid entries yet.</p>")
    return page(board, "Decoder Challenge", "".join(parts))


def records_page(board):
    rows = []
    for r in board["results"]:
        for task, v in sorted(r["envelope"].get("verdicts", {}).items()):
            if v.get("significant_record"):
                rows.append(f"<tr><td>{esc(task)}</td><td>{esc(r['training_regime'])}</td>"
                            f"<td>{esc(r['submission_id'])}</td><td class=n>{v.get('reduction_pooled', 0):.1%}</td>"
                            f"<td class=n>{attempts_of(board, r['submission_id'])}</td>"
                            f"<td><a href=\"{esc(r['run_url'])}\">run</a></td></tr>")
    body = ("<table><tr><th>Task</th><th>Regime</th><th>Entry</th><th class=n>Reduction (seeds A+B)</th>"
            "<th class=n>Attempts</th><th></th></tr>" + "".join(rows) + "</table>") if rows else \
        "<p class=muted>No significant records yet. The reigning records are the pinned baselines.</p>"
    return page(board, "Significant records", body)


def attempts_page(board):
    rows = [f"<tr><td>{esc(a['submission_id'])}</td><td>{esc(', '.join(a['authors']))}</td>"
            f"<td>{esc(', '.join(a['claims']))}</td><td>{esc(a['training_regime'])}</td>"
            f"<td>{esc(', '.join(a['significant_records']) or 'none')}</td>"
            f"<td><a href=\"{esc(a['run_url'])}\">run</a></td></tr>" for a in board["attempts"]]
    body = ("<p>Every official significant-record attempt and its outcome. Each author has at most three attempts per "
            "task and task version, across both regimes.</p>"
            + ("<table><tr><th>Entry</th><th>Authors</th><th>Claimed</th><th>Regime</th><th>Significant records</th>"
               "<th></th></tr>" + "".join(rows) + "</table>" if rows else "<p class=muted>No attempts yet.</p>"))
    return page(board, "Attempt ledger", body)


def build(out, root=ROOT):
    out = pathlib.Path(out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    board = load(root)
    (out / "style.css").write_text(CSS)
    (out / "index.html").write_text(board_page(board))
    (out / "significant-records.html").write_text(records_page(board))
    (out / "attempts.html").write_text(attempts_page(board))
    (out / "leaderboard.json").write_text(json.dumps(
        {"label": "official" if board["suite"].get("frozen") else "draft", "leaders": board["leaders"],
         "results": [{k: r[k] for k in ("submission_id", "training_regime", "authors", "baseline", "run_url")}
                     | {"tasks": {t: e["claimant"].get("pooled") for t, e in r["envelope"].get("tasks", {}).items()},
                        "valid_tasks": r["envelope"].get("valid_tasks"), "verdicts": r["envelope"].get("verdicts")}
                     for r in board["results"]]}, indent=1) + "\n")
    (out / ".nojekyll").write_text("")
    return board


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    board = build(args.out)
    print(f"built {len(board['results'])} results over {len(board['tasks'])} tasks into {args.out}")


if __name__ == "__main__":
    main()
