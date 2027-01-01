"""Build the Decoder Challenge board into a directory: pages and exports.

    python site/build.py --out build/site

The site is never committed: site.yml rebuilds it from main and deploys it to
GitHub Pages as an Actions artifact. It has the synthesis board's look and
page structure (the shared assets and page shell are copied from
unitaryfoundation/synthesis-challenge), with decoder data: official results,
reigning records and the attempt ledger under board/. Standard library only.
"""

import argparse
import pathlib
import shutil
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import site_assets  # noqa: E402
import site_compare  # noqa: E402
import site_exports  # noqa: E402
import site_fieldnotes  # noqa: E402
import site_fonts  # noqa: E402
import site_og_image  # noqa: E402
import site_pages  # noqa: E402
import site_refs  # noqa: E402
from site_data import ROOT, load_board  # noqa: E402
from site_render import OG_IMAGE_PATH  # noqa: E402


def write(out, rel, text, pages):
    p = out / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    if rel.endswith(".html") and rel != "404.html":
        pages.append(rel)


def build(out, root=ROOT, rescore=None, pending=None, fonts=False):
    out = pathlib.Path(out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    board = load_board(root, rescore, pending=pending)
    status = board["status"]
    pages = []
    if fonts:
        site_fonts.write_fonts(out)
    write(out, "style.css", (site_fonts.font_css() if fonts else "") + site_assets.CSS + site_assets.BOARD_CSS, pages)
    (out / OG_IMAGE_PATH).write_bytes(site_og_image.og_image_png())
    write(out, "favicon.svg", site_assets.FAVICON, pages)
    write(out, "index.html", site_pages.home_page(board), pages)
    write(out, "rules.html", site_pages.rules_page(board), pages)
    write(out, "significant-records.html", site_pages.significant_records_page(board), pages)
    write(out, "compare.html", site_compare.compare_page(board), pages)
    write(out, "attempts.html", site_pages.attempts_page(board), pages)
    write(out, "faq.html", site_pages.faq_page(board), pages)
    write(out, "glossary.html", site_pages.glossary_page(board), pages)
    write(out, "references.html", site_refs.references_page(status, root), pages)
    notes = site_fieldnotes.load_fieldnotes(root)
    write(out, "fieldnotes.html", site_fieldnotes.fieldnotes_index_page(board, notes), pages)
    for note in notes:
        write(out, note["href"], site_fieldnotes.fieldnote_detail_page(board, note), pages)
    write(out, "404.html", site_pages.not_found_page(status), pages)
    for name in board["tasks"]:
        write(out, f"tasks/{name}.html", site_pages.task_page(board, name), pages)
    for sid in board["entries"]:
        write(out, f"entries/{sid}.html", site_pages.entry_page(board, sid), pages)
        write(out, f"badges/{sid}.json", site_exports.badge_json(board, sid), pages)
    for p in board.get("pending") or []:
        sid = p["submission_id"]
        write(out, f"entries/{sid}.html", site_pages.pending_entry_page(board, p), pages)
    write(out, "leaderboard.json", site_exports.leaderboard_json(board), pages)
    write(out, "leaderboard.csv", site_exports.leaderboard_csv(board), pages)
    write(out, "stats.json", site_exports.stats_json(board), pages)
    write(out, "feed.xml", site_exports.feed_xml(board), pages)
    write(out, "robots.txt", site_exports.robots_txt(), pages)
    write(out, "llms.txt", site_exports.llms_txt(board), pages)
    write(out, "sitemap.xml", site_exports.sitemap_xml([*pages, "feed.xml"], site_exports.page_dates(board)), [])
    # GitHub Pages must serve files as they are, including names with dots.
    (out / ".nojekyll").write_text("")
    return board


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--rescore", help="the last weekly re-score (evaluator/rescore_board.py --json); may be missing")
    ap.add_argument("--pending", help="pending entries JSON (verify/awaiting_maintainer.py --pending-out); may be missing")
    ap.add_argument("--fonts", action="store_true",
                    help="download the pinned web fonts and serve them with the pages, as the deploy does; without "
                         "it the pages use system fonts and the build needs no network")
    args = ap.parse_args()
    board = build(args.out, rescore=args.rescore, pending=args.pending, fonts=args.fonts)
    print(f"built {len(board['entries'])} results over {len(board['tasks'])} tasks into {args.out}")


if __name__ == "__main__":
    main()
