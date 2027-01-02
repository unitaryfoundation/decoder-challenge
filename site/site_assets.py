# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: site/site_assets.py
#   commit: f1db4f9bdf684a7c9e82f06eed2b4baf9b363f89
#   adapted: the shared look without the rules this board has no markup for (issue #309), with a logo of its own and one set of table.board rules; BOARD_CSS (the synthesis board's styles) plus stats, regime, leader, per-basis, level, scroll-wrapper, narrow-screen, chart, chart-key, current-page, notes, skip-link and challenges styles for the decoder board;
#     upstream's badge, tag-filter and fieldnote styles not ported (this board has none of those)
"""Static assets of the site: the palette, the inline SVG marks and icons, and the shared CSS."""

# Palette (single source of truth; the CSS :root and the inline SVGs all draw
# from these). Adopts the Unitary Foundation brand: deep purple as the readable
# primary accent, signature bright yellow as the highlight (records, hero glow,
# logo), near-black surfaces. Green is kept as the functional tier
# signal (certified exact) for chart and badge legibility.
ACCENT = "#36006c"  # UF deep purple (links, accents, stars) — reads on white
HILITE = "#ffff00"  # UF signature yellow (logo, hero glow, records)
EXACT = "#059669"  # certified-exact green, on light backgrounds
DARK = "#111111"  # near-black surface: hero background + logo/UI tiles

# Logo mark: two lit detection events joined by a path on a 3 x 3 grid of checks, on a dark tile: what a decoder works
# out. Used for the favicon and the footer, and drawn again in site_og_image.py. All attributes quoted so it is valid
# as a standalone SVG file (parsed as XML) and inline in HTML.
MARK_EVENTS = ((16, 16), (48, 32))
MARK_PATH = ((16, 16), (32, 16), (32, 32), (48, 32))
MARK_QUIET = ((48, 16), (16, 32), (16, 48), (32, 48), (48, 48))


def _mark():
    dots = "".join(f'<circle cx="{x}" cy="{y}" r="4"/>' for x, y in MARK_QUIET)
    lit = "".join(f'<circle cx="{x}" cy="{y}" r="7"/>' for x, y in MARK_EVENTS)
    path = " ".join(f"{x},{y}" for x, y in MARK_PATH)
    return (f'<rect x="1" y="1" width="62" height="62" rx="14" fill="{DARK}" '
            f'stroke="rgba(255,255,255,0.16)" stroke-width="1.5"/><g fill="#ffffff" opacity="0.75">{dots}</g>'
            f'<polyline points="{path}" fill="none" stroke="{HILITE}" stroke-width="5" stroke-linecap="round" '
            f'stroke-linejoin="round"/><g fill="{HILITE}">{lit}</g>')


MARK = _mark()

FAVICON = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">' + MARK + "</svg>"

# Decorative flow-line layer for the hero background, drifting trails along smooth
# ribbons (opt-in via ?bg=1; CSS animates dashoffset, off under reduced-motion).
HERO_FLOW = (
    '<svg class=heroflow viewBox="0 0 1200 360" '
    'preserveAspectRatio="xMidYMid slice" aria-hidden="true">'
    '<path d="M-60,90 C250,20 450,260 760,150 S1160,40 1300,120"/>'
    '<path d="M-60,205 C200,300 500,80 790,225 S1110,265 1300,180"/>'
    '<path d="M-60,300 C300,180 520,360 820,255 S1130,120 1300,300"/>'
    '<path d="M-60,40 C220,140 480,-20 760,90 S1090,180 1300,50"/>'
    '<path d="M-60,260 C280,360 540,200 800,320 S1190,220 1300,260"/>'
    "</svg>"
)

# The Unitary Foundation wordmark (yellow notched block + black lettering), used
# in the hero to co-brand the challenge as a UF project. Sized via CSS (.uflogo);
# the black text reads on the yellow block against any background.
UF_LOGO = (
    '<svg class=uflogo viewBox="0 0 295 69" fill="none" '
    'xmlns="http://www.w3.org/2000/svg" role="img" '
    'aria-label="Unitary Foundation">'
    '<path fill-rule="evenodd" clip-rule="evenodd" d="M197.618 0.5H0.166016V68.5'
    'H294.833V35.2556H197.618V0.5Z" fill="#FFFF00"/>'
    '<path d="M30.4623 32.9741H0.166992V2.67886H6.36507V27.0078H24.4959V2.67886'
    "H30.4623V32.9741ZM60.977 8.87694V32.9741H55.0106V14.8433H42.8462V32.9741"
    "H36.8798V8.87694H60.977ZM73.1668 1.11486V5.80686H67.2004V1.11486H73.1668Z"
    "M67.2004 9.22449H73.1668V32.9741H67.2004V9.22449ZM85.329 14.8433V27.0078"
    "H97.4934V32.9741H79.3626V0.999007H85.329V8.87694H97.4934V14.8433H85.329Z"
    "M127.959 8.81901V32.9162H103.63V18.4347H121.761V14.4958H103.63V8.81901"
    "H127.959ZM121.761 27.5291V23.3584H109.828V27.5291H121.761ZM153.007 8.87694"
    "V20.8097H146.809V14.8433H140.206V32.9741H134.008V8.87694H153.007ZM182.542 "
    "32.9741L172.463 42.9374H167.771V39.0563L174.085 32.9741H158.445V8.87694"
    'H164.411V27.0078H176.576V8.87694H182.542V32.9741Z" fill="black"/>'
    '<path d="M6.13336 44.4082V50.6062H30.2306V56.5726H6.13336V68.7371H0.166992'
    "V38.4418H30.2306V44.4082H6.13336ZM61.2087 44.6399V68.7371H36.8798V44.6399"
    "H61.2087ZM55.0106 50.6062H43.0779V62.7707H55.0106V50.6062ZM91.5239 68.7371"
    "H67.4267V44.6399H73.3931V62.7707H85.5575V44.6399H91.5239V68.7371ZM121.731 "
    "44.6399V68.7371H115.765V50.6062H103.601V68.7371H97.6342V44.6399H121.731Z"
    "M152.284 36.5882V68.7371H127.955V44.6399H146.086V36.5882H152.284ZM146.086 "
    "62.7707V50.6062H133.921V62.7707H146.086ZM182.604 44.5819V68.6791H158.275"
    "V54.1977H176.406V50.2587H158.275V44.5819H182.604ZM176.406 63.292V59.1214"
    "H164.473V63.292H176.406ZM194.619 50.6062V62.7707H206.783V68.7371H188.653"
    "V36.7619H194.619V44.6399H206.783V50.6062H194.619ZM218.887 36.8778V41.5698"
    "H212.92V36.8778H218.887ZM212.92 44.9874H218.887V68.7371H212.92V44.9874Z"
    "M249.411 44.6399V68.7371H225.083V44.6399H249.411ZM243.213 50.6062H231.281"
    "V62.7707H243.213V50.6062ZM279.727 44.6399V68.7371H273.76V50.6062H261.596"
    'V68.7371H255.629V44.6399H279.727Z" fill="black"/>'
    "</svg>"
)

# GitHub mark (official octocat silhouette), inherits the link color.
GH_ICON = (
    '<svg viewBox="0 0 16 16" width="18" height="18" fill="currentColor" '
    'aria-hidden="true"><path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 '
    "5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49"
    "-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 "
    "1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78"
    "-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 "
    "0 0 .67-.21 2.2.82a7.6 7.6 0 0 1 2-.27c.68 0 1.36.09 2 .27 1.53-1.04 "
    "2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07"
    "-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 "
    '.21.15.46.55.38A8.01 8.01 0 0 0 16 8c0-4.42-3.58-8-8-8z"/></svg>'
)

# share icons (monochrome, currentColor). Brand glyphs for X / Bluesky /
# LinkedIn; a link glyph for copy.
LINK_ICON = (
    '<svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor"'
    ' aria-hidden="true"><path d="M3.9 12c0-1.71 1.39-3.1 3.1-3.1h4V7H7'
    "c-2.76 0-5 2.24-5 5s2.24 5 5 5h4v-1.9H7c-1.71 0-3.1-1.39-3.1-3.1z"
    "M8 13h8v-2H8v2zm9-6h-4v1.9h4c1.71 0 3.1 1.39 3.1 3.1s-1.39 3.1-3.1"
    ' 3.1h-4V17h4c2.76 0 5-2.24 5-5s-2.24-5-5-5z"/></svg>'
)
X_ICON = (
    '<svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor" '
    'aria-hidden="true"><path d="M18.244 2.25h3.308l-7.227 8.26 8.502 '
    "11.24H16.17l-5.214-6.817L4.99 21.75H1.68l7.73-8.835L1.254 2.25H8.08"
    'l4.713 6.231zm-1.161 17.52h1.833L7.084 4.126H5.117z"/></svg>'
)
BSKY_ICON = (
    '<svg viewBox="0 0 568 501" width="18" height="18" '
    'fill="currentColor" aria-hidden="true"><path d="M123.121 33.664C'
    "188.241 82.553 258.281 181.68 284 234.873c25.719-53.193 95.759"
    "-152.32 160.879-201.21C491.866-1.611 568-28.906 568 57.947c0 "
    "17.346-9.945 145.713-15.778 166.555-20.275 72.453-94.155 90.933"
    "-159.875 79.748C507.222 323.8 536.444 388.56 473.333 453.32c"
    "-119.86 122.992-172.272-30.859-185.702-70.281-2.462-7.227-3.614"
    "-10.608-3.631-7.733-.017-2.875-1.169.506-3.631 7.733-13.43 39.422"
    "-65.842 193.273-185.702 70.281-63.111-64.76-33.889-129.52 80.986"
    "-149.071-65.72 11.185-139.6-7.295-159.875-79.748C9.945 203.66 0 "
    '75.293 0 57.947 0-28.906 76.135-1.611 123.121 33.664Z"/></svg>'
)
LI_ICON = (
    '<svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor" '
    'aria-hidden="true"><path d="M20.447 20.452h-3.554v-5.569c0-1.328'
    "-.027-3.037-1.852-3.037-1.853 0-2.136 1.445-2.136 2.939v5.667H9.351"
    "V9h3.414v1.561h.046c.477-.9 1.637-1.85 3.37-1.85 3.601 0 4.267 2.37 "
    "4.267 5.455v6.286zM5.337 7.433a2.062 2.062 0 01-2.063-2.065 2.064 "
    "2.064 0 112.063 2.065zm1.782 13.019H3.555V9h3.564v11.452zM22.225 0H"
    "1.771C.792 0 0 .774 0 1.729v20.542C0 23.227.792 24 1.771 24h20.451C"
    '23.2 24 24 23.227 24 22.271V1.729C24 .774 23.2 0 22.225 0z"/></svg>'
)

CSS = f"""
:root{{--ink:#0f172a;--mut:#64748b;--ln:#d9dfe9;--ac:{ACCENT};--ex:{EXACT};
--dark:{DARK};--bg:#fbfbfd;--soft:#f8fafc}}
*{{box-sizing:border-box}}
/* Unitary Foundation type stack: Manrope for body and page-level headings
   (H1/H2, per UF homepage), Space Grotesk for in-container display text,
   Space Mono for code. Served from the site (site_fonts.py). */
body{{font-family:'Manrope',system-ui,-apple-system,sans-serif;
color:var(--ink);margin:0;background:var(--bg);line-height:1.55}}
h1,h2{{font-family:'Manrope',system-ui,sans-serif;letter-spacing:-.01em}}
h3{{font-family:'Space Grotesk',
'Manrope',system-ui,sans-serif;letter-spacing:-.01em}}
.wrap{{max-width:1080px;margin:0 auto;padding:0 24px}}
header.hero{{background:
radial-gradient(115% 130% at 50% -25%,rgba(255,255,0,.18),transparent 60%),
repeating-linear-gradient(0deg,transparent 0 27px,rgba(255,255,255,.05) 27px 28px),
repeating-linear-gradient(90deg,transparent 0 27px,rgba(255,255,255,.05) 27px 28px),
var(--dark);color:#fff;padding:54px 0 50px;
position:relative;overflow:hidden;
border-bottom:4px solid {HILITE}}}
header.hero>.wrap{{position:relative;z-index:1}}
.heroflow{{position:absolute;inset:0;width:100%;height:100%;z-index:0;
pointer-events:none}}
.heroflow path{{fill:none;stroke:{HILITE};stroke-width:1.5;opacity:.10;
stroke-linecap:round;stroke-dasharray:130 420;
animation:flowtrail 15s linear infinite}}
.heroflow path:nth-child(2){{opacity:.07;animation-duration:21s;animation-delay:-4s}}
.heroflow path:nth-child(3){{opacity:.08;animation-duration:26s;animation-delay:-9s}}
.heroflow path:nth-child(4){{opacity:.06;animation-duration:18s;animation-delay:-2s}}
.heroflow path:nth-child(5){{opacity:.05;animation-duration:30s;animation-delay:-13s}}
@keyframes flowtrail{{to{{stroke-dashoffset:-1100}}}}
@media (prefers-reduced-motion:reduce){{.heroflow path{{animation:none;opacity:.06}}}}
.brand{{display:flex;align-items:center;justify-content:space-between;
gap:16px;margin:0 0 18px}}
.brandmark{{display:flex;align-items:center;gap:16px}}
.brand .brandmark svg{{flex:0 0 auto}}
.uflogo{{height:38px;width:auto;display:block;
filter:drop-shadow(0 4px 14px rgba(0,0,0,.35))}}
header.hero h1{{font-size:clamp(30px,6vw,44px);margin:0;letter-spacing:-1px}}
header.hero p{{font-size:18px;max-width:640px;margin:0;color:#e4e4e7}}
header.hero p a{{color:{HILITE};text-decoration:underline}}
header.hero p a:hover{{background:{HILITE};color:#111;text-decoration:none}}
.topnav{{display:flex;flex-wrap:wrap;gap:10px;margin-top:20px}}
.topnav a{{display:inline-flex;align-items:center;gap:7px;color:#e4e4e7;
font-family:'Space Mono',ui-monospace,monospace;
font-size:14px;font-weight:700;padding:7px 14px;
border:1px solid rgba(255,255,255,.18);border-radius:8px;
background:rgba(255,255,255,.06)}}
.topnav a:hover{{background:{HILITE};color:#111;border-color:{HILITE}}}
.statsbar{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));
gap:14px;margin:28px 0 8px}}
.stat-card{{border:1px solid var(--ln);border-radius:14px;padding:18px 20px;
background:var(--soft)}}
.stat-card .v{{font-size:34px;font-weight:700;line-height:1.05;
font-variant-numeric:tabular-nums}}
.stat-card .l{{font-size:13px;color:var(--mut);margin-top:6px}}
.stat-card .sub{{font-size:12.5px;margin-top:5px;color:var(--mut)}}
.stat-card .sub a{{font-family:'Space Mono',ui-monospace,monospace;
color:var(--ink)}}
.lbcta{{flex:0 0 auto;font-size:13px;font-weight:700;color:#fff;
font-family:'Space Mono',ui-monospace,monospace;
background:var(--ac);border:none;border-radius:8px;padding:8px 14px;
text-decoration:none;cursor:pointer;transition:background .15s}}
.lbcta:hover{{background:#5b21b6}}
.herocta{{padding:9px 16px;font-size:14px;
box-shadow:0 4px 14px rgba(0,0,0,.35)}}
.codeblock{{background:var(--dark);border-radius:10px;padding:12px 14px 14px}}
/* the pre is the horizontal scroller; each command stays on its own line
   (no wrap) so a long clone URL can't bleed into the next command */
.codeblock pre{{margin:0;white-space:pre;overflow-x:auto}}
.codeblock code{{display:block;color:#e4e4e7;font-size:13px;line-height:1.7;
white-space:pre;background:none;padding:0;border:none}}
.codeblock ::selection{{background:#4f46e5;color:#fff}}
.how{{display:grid;grid-template-columns:repeat(3,1fr);gap:20px;margin:40px 0}}
.how .card{{border:1px solid var(--ln);border-radius:12px;padding:20px;
background:var(--soft);display:block;color:inherit;text-decoration:none}}
.how .n{{display:inline-flex;width:26px;height:26px;border-radius:50%;
background:var(--ac);color:#fff;align-items:center;justify-content:center;
font-size:14px;font-weight:700;margin-bottom:10px;
font-family:'Space Mono',ui-monospace,monospace}}
.how h3{{margin:.2rem 0;font-size:14px;
font-family:'Space Mono',ui-monospace,monospace;
text-transform:uppercase;letter-spacing:.03em}}
.how p{{margin:0;color:var(--mut);
font-size:14px}}
table.board{{border-collapse:collapse;width:100%;font-size:14px;margin:12px 0}}
table.board th,table.board td{{padding:6px 5px;text-align:left;border-bottom:1px solid var(--ln)}}
table.board th{{font-size:11px;text-transform:uppercase;letter-spacing:.04em;
font-family:'Space Mono',ui-monospace,monospace;color:var(--mut)}}
/* box-shadow stands in for the bottom border, which a collapsed table drops from a sticky cell. */
.board thead th{{position:sticky;top:0;z-index:3;
background:var(--bg);box-shadow:0 2px 0 var(--ln)}}
/* A name breaks at its hyphens, and inside a word only when one word alone is too long. */
table.board td:first-child{{overflow-wrap:break-word;min-width:14ch}}
table.board td.num,table.board th.num{{text-align:right;font-variant-numeric:tabular-nums}}
table.board td.num{{white-space:nowrap}}
table.board tr.divider td{{background:var(--soft);font-size:13px;color:var(--mut)}}
/* The note keeps to the visible part of a board that scrolls. */
.board tr.divider div{{position:sticky;left:5px;width:fit-content;max-width:min(1022px,calc(100vw - 76px))}}
.board tbody tr:hover{{background:#f6f3fb}}
.etal{{color:var(--mut)}}
/* phones: reclaim horizontal space and shrink oversized headers */
@media(max-width:560px){{.wrap{{padding:0 14px}}
header.hero{{padding:34px 0 30px}}
.statsbar{{grid-template-columns:repeat(2,1fr);gap:10px}}
.stat-card{{padding:14px 16px}}.stat-card .v{{font-size:27px}}}}
footer.foot{{margin-top:72px;border-top:1px solid var(--ln);
background:linear-gradient(180deg,var(--soft),var(--bg));color:var(--mut);
font-size:14px}}
.footmain{{max-width:1080px;margin:0 auto;padding:34px 24px 26px;display:flex;
flex-wrap:wrap;gap:24px;justify-content:space-between;align-items:flex-start}}
.footbrand{{max-width:360px}}
.footbrand .fb{{display:flex;align-items:center;gap:12px;margin-bottom:8px}}
.footbrand .fb span{{font-size:18px;font-weight:700;color:var(--ink)}}
.footbrand p{{margin:0;color:var(--mut)}}
.footlinks{{display:flex;flex-wrap:wrap;gap:8px 22px;align-items:center}}
.footlinks a{{display:inline-flex;align-items:center;gap:7px;color:var(--mut);
font-weight:600}}
.footlinks a:hover{{color:var(--ac);text-decoration:none}}
.footlinks svg{{width:16px;height:16px}}
.footbar{{border-top:1px solid var(--ln);text-align:center;padding:16px;
color:var(--mut);font-size:13px}}
a{{color:var(--ac);text-decoration:none}}a:hover{{text-decoration:underline}}
code{{background:var(--soft);padding:1px 5px;border-radius:4px;font-size:.9em}}
.faq{{max-width:72ch;margin:0;padding:12px 0;
border-bottom:1px solid var(--ln)}}
.faq h3{{display:inline;font-size:17px;margin:0}}
.faq p{{margin:8px 0 0;color:var(--mut);line-height:1.6}}
.notebody{{font-size:14px;line-height:1.55}}
.notebody h3,.notebody h4,.notebody h5{{margin:14px 0 6px}}
.notebody pre{{font-family:ui-monospace,monospace;font-size:12px;
background:var(--soft);border:1px solid var(--ln);border-radius:8px;
padding:10px;overflow-x:auto}}
.notebody code{{font-family:ui-monospace,monospace;font-size:12.5px;
background:var(--soft);padding:1px 4px;border-radius:4px}}
.notebody ul{{margin:6px 0 6px 20px}}
details{{margin:8px 0}}summary{{cursor:pointer;color:var(--ac);font-size:14px}}
.ref{{display:flex;gap:16px;padding:16px 0;border-bottom:1px solid var(--ln);
font-size:15px;line-height:1.55;scroll-margin-top:16px}}
.ref:target{{background:var(--soft);border-radius:8px;padding:16px 12px}}
.refkey{{flex:0 0 auto;width:170px;font-family:ui-monospace,monospace;
font-size:12px;color:var(--ac);word-break:break-all;text-decoration:none}}
a.refkey:hover{{text-decoration:underline}}
.refbody{{flex:1 1 0;min-width:0}}
.refauth{{color:var(--mut)}}
.reftitle{{font-style:italic}}
.refmeta{{color:var(--mut)}}
@media(max-width:680px){{.ref{{flex-direction:column;gap:4px}}
.refkey{{width:auto}}}}
@media(max-width:880px){{.how{{grid-template-columns:1fr}}}}
"""


# Board styles, appended to the shared look (as on the synthesis board), plus the decoder's.
BOARD_CSS = f"""
/* The first link of every page, shown only once it has keyboard focus. */
.skip{{position:absolute;left:12px;top:-60px;z-index:10;background:#fff;color:{ACCENT};font-weight:700;
 padding:10px 16px;border-radius:8px;border:2px solid {ACCENT}}}
.skip:focus{{top:12px}}
main:focus{{outline:none}}
.challenges{{max-width:1080px;margin:0 auto;padding:0 24px 24px}}
.challenges ul{{list-style:none;margin:0;padding:0;display:grid;gap:12px 24px;
 grid-template-columns:repeat(auto-fit,minmax(240px,1fr))}}
.challenges a{{display:block;font-weight:700}}
.draftbar{{background:{HILITE};color:{DARK};font-size:14px;padding:8px 0}}
.lvl{{display:inline-block;padding:1px 8px;border-radius:999px;font-size:12px;font-weight:700;
 border:1px solid var(--ln);white-space:nowrap}}
.lvl.significant_record{{background:{HILITE};color:{DARK};border-color:{DARK}}}
.lvl.valid{{background:transparent}}
.lvl.baseline{{background:var(--ln);color:var(--ink)}}
.lvl.draft{{background:#fef3c7;color:#92400e;border-color:#fde68a}}
.lvl.invalid{{background:#fdecec;color:#9b1c1c;border-color:#f5c2c2}}
.lvl.evidence{{background:#eef2ff;color:#3730a3;border-color:#c7d2fe}}
.adv{{font-size:12px;color:{ACCENT};font-weight:700}}
dl.facts{{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:4px 16px;font-size:14px}}
dl.facts dt{{font-weight:700}}
dl.facts dd{{overflow-wrap:anywhere}}
/* A SHA-256 or a task id wraps on a narrow screen; inside a code block, lines still scroll. */
code{{overflow-wrap:anywhere}}
header.hero code{{background:rgba(255,255,255,.14);color:inherit}}
.taskgrid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:16px}}
.taskcard{{border:1px solid var(--ln);border-radius:10px;padding:14px}}
.taskcard h3{{margin:0 0 6px;font-size:16px}}
/* A card is too narrow for labels beside values, whatever the width of the screen. */
.taskcard dl.facts{{grid-template-columns:minmax(0,1fr);gap:0}}
.taskcard dl.facts dt{{margin-top:8px}}
.taskcard dl.facts dd{{margin:0}}
.participate{{margin:28px 0}}
.participate .how{{margin:12px 0;padding:0;list-style:none}}
.stat-card .v{{color:{ACCENT}}}
.stat-card a{{text-decoration:underline}}
/* Every page but the board: breadcrumbs and a lower hero. */
header.compact{{padding:22px 0 20px}}
header.compact .brand{{margin:0 0 10px}}
header.compact .uflogo{{height:28px}}
header.compact h1{{font-size:clamp(24px,5vw,32px);overflow-wrap:anywhere}}
header.compact p{{font-size:16px;max-width:760px}}
header.compact .topnav{{margin-top:14px;gap:8px}}
header.compact .topnav a{{font-size:13px;padding:5px 11px}}
.crumbs ol{{display:flex;flex-wrap:wrap;list-style:none;margin:0 0 4px;padding:0;font-size:14px;color:#e4e4e7}}
.crumbs li{{overflow-wrap:anywhere}}
.crumbs li+li::before{{content:"\\203A";margin:0 8px;color:#a1a1aa}}
.crumbs a{{color:{HILITE};text-decoration:underline}}
.track,.faq [id],h2[id]{{scroll-margin-top:16px}}
/* An entry's facts on one task, in cards. */
.factgrid{{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));grid-template-rows:auto auto 1fr;gap:14px;
 align-items:start;margin:12px 0 24px}}
/* Cost is the longest card, so it has a column of its own beside the others. */
.factcard:nth-child(2){{grid-area:1/2/4}}
.factcard{{border:1px solid var(--ln);border-radius:10px;padding:14px 16px}}
.factcard h4{{margin:0 0 8px;font-size:15px}}
.factcard dl.facts{{grid-template-columns:minmax(0,2fr) minmax(0,3fr);margin:0}}
.factcard dl.facts dd{{margin:0}}
dl.kv{{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:0 12px;margin:0}}
dl.facts dl.kv dt{{font-weight:400;margin:0}}
.checklist{{list-style:none;margin:8px 0;padding:0;font-size:14px}}
.checklist li{{display:flex;gap:10px;padding:4px 0}}
.checklist li>div{{min-width:0;overflow-wrap:anywhere}}
.checklist .more{{margin:2px 0}}
.mk{{flex:none;font-weight:700}}
.mk.yes{{color:#047857}}
.mk.no{{color:#9b1c1c}}
/* A table's further columns, shown while the checkbox above it is ticked. */
.coltoggle,.vertoggle{{accent-color:{ACCENT};width:16px;height:16px;margin:0 8px 0 0;vertical-align:-3px}}
.coltoggle+label,.vertoggle+label{{font-size:14px;cursor:pointer;margin-right:16px}}
.coltoggle:not(:checked)~.boardwrap .sec{{display:none}}
.vertoggle:not(:checked)~.boardwrap .oldver{{display:none}}
/* The comparison page: one checkbox per entry. compare.html carries the rules that hide an unticked entry's rows. */
.picks{{border:1px solid var(--ln);border-radius:10px;padding:8px 14px 10px;margin:12px 0;font-size:14px;
 display:flex;flex-wrap:wrap;gap:6px 20px}}
.picks legend{{font-weight:700;padding:0 6px}}
.picks label{{display:inline-flex;align-items:center;gap:8px;cursor:pointer;min-width:0;overflow-wrap:anywhere}}
.picks input{{accent-color:{ACCENT};width:16px;height:16px;margin:0;flex:none}}
.lvl.version{{background:var(--soft);color:var(--mut)}}
.mk.none{{color:var(--mut)}}
/* A row of steps with an arrow between them. On a narrow screen the steps stack and the arrows point down. */
.flow{{display:grid;grid-auto-flow:column;grid-auto-columns:minmax(0,1fr);gap:22px;list-style:none;margin:12px 0 18px;padding:0;
 font-size:13px}}
.flow li{{position:relative;border:1px solid var(--ln);border-radius:10px;padding:12px;background:var(--soft)}}
.flow li+li::before{{content:"\\2192";position:absolute;left:-22px;width:22px;top:50%;transform:translateY(-50%);
 text-align:center;color:var(--ac);font-weight:700}}
.flow p{{margin:4px 0 0;color:var(--mut)}}
.flow.seven{{gap:18px}}
.flow.seven li{{padding:10px 8px}}
.flow.seven li+li::before{{left:-18px;width:18px}}
.flow .n{{color:{ACCENT};font-weight:700}}
.flow .outcome{{color:var(--ink)}}
.flow .end{{display:flex;align-items:center;justify-content:center;text-align:center;background:#fff;border-color:{ACCENT}}}
.flow .end.yes{{background:{HILITE};border-color:{DARK}}}
.flow .end.no{{border-color:var(--ln)}}
.icon{{display:block;width:64px;height:40px;margin:0 auto 8px;overflow:visible}}
.icon path,.icon rect,.icon circle{{fill:none;stroke:{ACCENT};stroke-width:2}}
.icon rect{{fill:#fff}}
.icon .on{{fill:{HILITE};stroke:{DARK}}}
.icon .err{{fill:none;stroke:#9b1c1c}}
.icon .ok{{stroke:#047857;stroke-width:3}}
.icon text{{font-size:14px;font-weight:700;fill:var(--ink)}}
.icon .hot{{fill:{ACCENT}}}
.points{{padding-left:20px}}
.points li{{margin:6px 0}}
/* Drawn 95% intervals. Each fills its cell, so the record's band runs through every row. */
table.board td.strips{{position:relative;min-width:150px}}
.strip{{position:absolute;inset:0;width:100%;height:100%}}
.strip .band{{fill:{HILITE};fill-opacity:.55}}
.strip .ci{{stroke:{ACCENT};stroke-width:2}}
.strip .pt{{fill:{ACCENT}}}
.stripkey .strip{{position:static;width:36px;height:14px;flex:none}}
/* A term of the glossary, at its first use on a page: its definition is the tooltip, and it links to the glossary. */
.term{{color:inherit}}
.term abbr{{text-decoration:underline dotted;text-underline-offset:3px;cursor:help}}
.glossary{{max-width:76ch}}
.glossary>div{{padding:12px 0;border-bottom:1px solid var(--ln);scroll-margin-top:16px}}
.glossary>div:target{{background:var(--soft)}}
.glossary dt{{font-weight:700}}
.glossary dd{{margin:4px 0 0}}
.chart{{max-width:640px}}
.chart .ax{{stroke:var(--mut);stroke-width:1}}
.chart .run{{fill:none;stroke:{ACCENT};stroke-width:2}}
.chart .front{{fill:none;stroke:{ACCENT};stroke-opacity:.45;stroke-width:1.5}}
.chart .pt{{fill:{ACCENT}}}
.chart .pt.sig{{fill:{HILITE};stroke:{DARK};stroke-width:1.5}}
.chart .pt.baseline{{fill:var(--mut)}}
.chart .pt.instance_specific{{fill:#fff;stroke:{ACCENT};stroke-width:2}}
.chart text{{font-size:11px;fill:var(--mut)}}
/* A dot's name stays readable where the frontier passes behind it. */
.chart .pt~text{{paint-order:stroke;stroke:var(--bg);stroke-width:4px;stroke-linejoin:round}}
.chart .grid{{stroke:var(--ln);stroke-width:1}}
.chart .base{{stroke:var(--mut);stroke-width:1.2;stroke-dasharray:5 4}}
.chart .basel{{font-size:10.5px;fill:var(--mut)}}
figure.progress{{margin:10px 0 18px}}
figure.progress svg{{width:100%;height:auto;display:block}}
.notebox{{border:1px solid var(--ln);border-radius:10px;padding:4px 18px;margin:8px 0 14px;background:var(--soft)}}
.selfrep{{color:var(--mut);font-style:italic}}
.regime{{font-size:13px;font-weight:700;text-transform:uppercase;letter-spacing:.04em;color:var(--mut);margin:14px 0 4px}}
.leader{{font-size:14px;margin:4px 0 8px}}
.leader b{{background:{HILITE};color:{DARK};padding:0 4px}}
.taskcard .note{{margin:8px 0 0}}
.basis{{white-space:nowrap;font-size:13px;color:var(--mut)}}
.note{{font-size:13px;color:var(--mut)}}
.topnav a[aria-current]{{color:{HILITE};border-color:{HILITE}}}
.chartkey{{display:flex;flex-wrap:wrap;gap:4px 18px;list-style:none;margin:0 0 6px;padding:0}}
.chartkey li{{display:inline-flex;align-items:center;gap:6px}}
figure.progress .chartkey svg{{width:22px;height:14px;flex:none}}
.more{{margin:6px 0}}
.more summary{{cursor:pointer;font-weight:700}}
.more p{{margin:6px 0}}
/* A board too wide for the page scrolls sideways inside its wrapper, which takes keyboard focus. */
.boardwrap{{overflow-x:auto;-webkit-overflow-scrolling:touch;margin:12px 0;
 /* A shadow at each edge that hides more columns: the page-coloured layers scroll with the table and cover it. */
 background:linear-gradient(90deg,var(--bg) 30%,transparent) 0 0/40px 100% no-repeat local,
 linear-gradient(270deg,var(--bg) 30%,transparent) 100% 0/40px 100% no-repeat local,
 linear-gradient(90deg,rgba(17,17,17,.28),transparent) 0 0/14px 100% no-repeat scroll,
 linear-gradient(270deg,rgba(17,17,17,.28),transparent) 100% 0/14px 100% no-repeat scroll}}
.boardwrap:focus-visible{{outline:2px solid {ACCENT};outline-offset:2px}}
/* Narrow screens: each row becomes a card, so every field stays visible without a horizontal scroll. The header is
   dropped; each cell has a line of its own, its label (data-label) left and its value right. The label floats, so a
   value of several links or lines wraps as text beside it. */
@media(max-width:820px){{
table.board,.board tbody{{display:block}}
.board thead{{display:none}}
.board tr{{display:flex;flex-wrap:wrap;align-items:baseline;position:relative;
border:1px solid var(--ln);border-radius:12px;margin:0 0 8px;
padding:9px 12px 8px;background:var(--soft)}}
table.board td{{display:block;flex:0 0 100%;min-width:0;padding:4px 0;border:0;text-align:right;
 overflow-wrap:anywhere}}
table.board td+td{{border-top:1px solid var(--ln)}}
table.board td::before{{content:attr(data-label);float:left;margin-right:16px;line-height:20px;color:var(--mut);
font-family:'Space Mono',ui-monospace,monospace;font-size:11px;
text-transform:uppercase;letter-spacing:.04em;text-align:left}}
table.board td::after{{content:"";display:block;clear:both}}
table.board td.num{{white-space:normal}}
.board tr.divider td{{text-align:left}}
.board tr.divider td::before{{content:none}}
table.board td.strips{{min-height:30px;min-width:0}}
.strips .strip{{inset:2px 0 2px auto;width:55%;height:calc(100% - 4px)}}
}}
@media(max-width:900px){{
.flow{{grid-auto-flow:row}}
.flow li+li::before{{content:"\\2193"}}
.flow li+li::before,.flow.seven li+li::before{{left:0;width:100%;top:-11px}}
.flow.seven li+li::before{{top:-9px}}
.flow.seven li{{display:flex;gap:14px;align-items:center}}
.flow.seven li>div{{min-width:0}}
.icon{{flex:none;margin:0}}
}}
@media(max-width:820px){{.factgrid{{display:block}}
.factcard{{margin:0 0 14px}}}}
@media(max-width:560px){{
header.compact{{padding:18px 0 16px}}
dl.facts,.factcard dl.facts{{grid-template-columns:minmax(0,1fr);gap:0}}
dl.facts dt{{margin-top:8px}}
dl.facts dd{{margin:0}}
}}
"""
