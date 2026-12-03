"""USAID Country Roadmaps, rebuilt: the scores, indicators and country roadmap PDFs of roadmaps.usaid.gov.
Flask + SQLite (rm.db from tools/roadmaps.py). Served under a path prefix (X-Forwarded-Prefix)."""
import os, re, sqlite3, threading
from markupsafe import Markup, escape
from flask import Flask, render_template, request, abort, send_file, url_for, jsonify
import rebuilt_strip  # the shared "USAID, Rebuilt" bar; owned by the usaid-rebuilt repo, do not edit the copy here

DATA = os.environ.get("RM_DATA", "/Volumes/8tb-ext/data/usaid-roadmaps")
DB = os.path.join(DATA, "rm.db")
WB = "https://web.archive.org/web/"
LANGS = {"en_us": "English", "es_es": "Español", "fr_fr": "Français", "pt_pt": "Português", "ar_sa": "العربية", "ru_ru": "Русский"}
app = Flask(__name__)
app.jinja_env.globals.update(rebuilt_css=Markup(rebuilt_strip.css_tag()), rebuilt_strip=Markup(rebuilt_strip.html("usaid-roadmaps")))


class Prefix:
    def __init__(self, wsgi):
        self.wsgi = wsgi

    def __call__(self, env, start):
        p = env.get("HTTP_X_FORWARDED_PREFIX", "")
        if p:
            env["SCRIPT_NAME"] = p.rstrip("/")
        return self.wsgi(env, start)


app.wsgi_app = Prefix(app.wsgi_app)
_local = threading.local()


def db():
    c = getattr(_local, "c", None)
    if c is None:
        c = _local.c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, check_same_thread=False, timeout=10)
        c.row_factory = sqlite3.Row
    return c


def years():
    return [r[0] for r in db().execute("select year from releases order by year")]


def slugify(s):
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")


# Country pages whose PDFs roadmaps.usaid.gov named differently (country slug -> name in the PDF file name).
PDF_NAME = {
    "burma-myanmar": "burma", "china-p-r-c": "china", "cote-d-ivoire": "cote_divoire", "gambia": "gambia_the",
    "guinea-bissau": "guineabissau", "korea-democratic-republic": "korea_north",
    "micronesia-federated-states": "micronesia_federated_states_of", "st-lucia": "saint_lucia",
    "st-vincent-and-grenadines": "saint_vincent_and_the_grenadines", "timor-leste": "timorleste",
    "west-bank-gaza": "west_bank_and_gaza",
}


def pdf_name(slug):
    return PDF_NAME.get(slug, slug.replace("-", "_"))


def countries():
    """id -> (slug, name) for countries that have scores or PDFs."""
    out = {}
    for r in db().execute("select id, slug, name from countries"):
        out[r["id"]] = (r["slug"], r["name"])
    return out


MO = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


@app.template_filter("d")
def fmt_ts(ts):
    return f"{MO[int(ts[4:6])]} {int(ts[6:8])}, {ts[:4]}" if ts and len(ts) >= 8 else ""


@app.template_filter("sc")
def fmt_score(x):
    return "" if x is None else f"{x:.2f}"


@app.template_filter("val")
def fmt_val(x):
    if x is None:
        return ""
    return f"{x:,.0f}" if abs(x) >= 1000 else (f"{x:.3g}" if abs(x) < 10 else f"{x:.1f}")


A_TAG = re.compile(r"""<a\s[^>]*href=['"](https?://[^'"]+)['"][^>]*>(.*?)</a>""", re.I | re.S)


@app.template_filter("links")
def fmt_links(text):
    """Metric descriptions carry source links as HTML: keep those links (escaped, http/https only), drop other tags."""
    out, last = [], 0
    for m in A_TAG.finditer(text or ""):
        out.append(escape(re.sub(r"<[^>]+>", "", text[last:m.start()])))
        out.append(Markup('<a href="{}" rel="nofollow">{}</a>').format(m.group(1), re.sub(r"<[^>]+>", "", m.group(2))))
        last = m.end()
    out.append(escape(re.sub(r"<[^>]+>", "", (text or "")[last:])))
    return Markup("").join(out)


app.jinja_env.globals.update(LANGS=LANGS, WB=WB, years=years)


def scatter(year, highlight=None):
    """The Roadmaps chart: commitment (x) against capacity (y), 0 to 1, one dot per country."""
    rows = db().execute("select s.*, c.slug, c.name from scores s join countries c on c.id=s.country_id where year=?", (year,)).fetchall()
    W, H, P = 640, 520, 46
    x = lambda v: P + v * (W - 2 * P)
    y = lambda v: H - P - v * (H - 2 * P)
    out = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="Commitment and capacity of {len(rows)} countries, fiscal year {year}" class="scatter">',
           f'<rect x="{P}" y="{P}" width="{W - 2 * P}" height="{H - 2 * P}" class="plot"/>',
           f'<line x1="{x(.5)}" y1="{P}" x2="{x(.5)}" y2="{H - P}" class="mid"/><line x1="{P}" y1="{y(.5)}" x2="{W - P}" y2="{y(.5)}" class="mid"/>']
    for t in (0, .25, .5, .75, 1):
        out.append(f'<text x="{x(t)}" y="{H - P + 18}" class="tick" text-anchor="middle">{t:g}</text>')
        out.append(f'<text x="{P - 8}" y="{y(t) + 4}" class="tick" text-anchor="end">{t:g}</text>')
    out.append(f'<text x="{W / 2}" y="{H - 6}" class="axis" text-anchor="middle">Commitment →</text>')
    out.append(f'<text x="14" y="{H / 2}" class="axis" text-anchor="middle" transform="rotate(-90 14 {H / 2})">Capacity →</text>')
    for r in rows:
        if r["commitment"] is None or r["capacity"] is None:
            continue
        hi = highlight and r["country_id"] == highlight
        out.append(f'<a href="{url_for("country", slug=r["slug"], year=year)}"><circle cx="{x(r["commitment"]):.1f}" cy="{y(r["capacity"]):.1f}" '
                   f'r="{8 if hi else 5}" class="{"hi" if hi else "dot"}"><title>{escape(r["name"])}: commitment {r["commitment"]:.2f}, capacity {r["capacity"]:.2f}</title></circle></a>')
        if hi:
            out.append(f'<text x="{x(r["commitment"]) + 11:.1f}" y="{y(r["capacity"]) + 4:.1f}" class="lbl">{escape(r["name"])}</text>')
    out.append("</svg>")
    return Markup("".join(out))


@app.route("/")
def home():
    ys = years()
    year = request.args.get("year", type=int) or ys[-1]
    if year not in ys:
        abort(404)
    rows = db().execute("select s.*, c.slug, c.name from scores s join countries c on c.id=s.country_id where year=? order by c.name", (year,)).fetchall()
    rel = db().execute("select * from releases where year=?", (year,)).fetchone()
    pdf_years = db().execute("select fy, count(distinct country) n from q where kind='pdf' and status='done' and fy is not null group by fy order by fy").fetchall()
    return render_template("rm_home.html", year=year, rows=rows, rel=rel, chart=scatter(year), pdf_years=pdf_years)


@app.route("/country/<slug>")
def country(slug):
    c = db().execute("select * from countries where slug=?", (slug,)).fetchone()
    if not c:
        abort(404)
    ys = years()
    year = request.args.get("year", type=int) or ys[-1]
    sc = {r["year"]: r for r in db().execute("select * from scores where country_id=?", (c["id"],))}
    if year not in sc and sc:
        year = max(sc)
    pslug = pdf_name(slug)
    pdfs = db().execute("select * from q where kind='pdf' and status='done' and (country=? or country=?) order by fy desc, lang",
                        (pslug, slug)).fetchall()
    by_fy = {}
    for p in pdfs:
        by_fy.setdefault(p["fy"], []).append(p)
    # each indicator's values for this country in the chosen release, latest year first
    inds = db().execute("select type, category, indicator, y, value from ivalues where year=? and country_id=? order by type desc, category, indicator, y",
                        (year, c["id"])).fetchall()
    table = {}
    for r in inds:
        t = table.setdefault((r["type"], r["category"], r["indicator"]), [])
        if r["value"] is not None:
            t.append((r["y"], r["value"]))
    return render_template("rm_country.html", c=c, year=year, sc=sc, by_fy=by_fy, table=table,
                           chart=scatter(year, c["id"]) if year in sc else None)


@app.route("/metrics")
def metrics():
    ys = years()
    year = request.args.get("year", type=int) or ys[-1]
    rows = db().execute("select * from metrics where year=? order by type desc, category, name", (year,)).fetchall()
    return render_template("rm_metrics.html", year=year, rows=rows)


@app.route("/roadmaps")
def roadmaps():
    rows = db().execute("select * from q where kind='pdf' and status='done' order by fy desc, lang").fetchall()
    who = {pdf_name(c["slug"]): (c["name"], c["slug"]) for c in db().execute("select slug, name from countries")}
    by_fy = {}
    for r in rows:
        if r["fy"]:
            key = who.get(r["country"], (r["country"].replace("_", " ").title(), None))
            by_fy.setdefault(r["fy"], {}).setdefault(key, []).append(r)
    by_fy = {fy: dict(sorted(d.items(), key=lambda kv: kv[0][0])) for fy, d in by_fy.items()}
    guides = [r for r in rows if not r["fy"]]
    return render_template("rm_roadmaps.html", by_fy=by_fy, guides=guides)


@app.route("/pdf/<h>.pdf")
def pdf(h):
    if not re.fullmatch(r"[0-9a-f]{40}", h):
        abort(404)
    r = db().execute("select * from q where path=? and status='done'", (f"raw/{h[:2]}/{h}.pdf",)).fetchone()
    if not r:
        abort(404)
    name = r["url"].rsplit("/", 1)[-1]
    return send_file(os.path.join(DATA, r["path"]), mimetype="application/pdf", download_name=name, max_age=86400 * 7)


def pdf_url(r):
    return url_for("pdf", h=r["path"].rsplit("/", 1)[-1][:-4])


app.jinja_env.globals.update(pdf_url=pdf_url)


@app.route("/about")
def about():
    rels = db().execute("select * from releases order by year").fetchall()
    n_pdf = db().execute("select count(*) from q where kind='pdf' and status='done'").fetchone()[0]
    return render_template("rm_about.html", rels=rels, n_pdf=n_pdf)


# ------------------------------------------------------------------ search across all USAID rebuilds
def found(q, total, results, more, capped=False):
    """What the search across all rebuilds (/usaid-rebuilt/search/) asks each one for: how many matches (capped: the
    count stopped there, the real number is higher) and the first few."""
    r = jsonify(q=q, total=total, capped=capped, more=more, results=results)
    r.headers["Cache-Control"] = "public, max-age=600"
    r.headers["X-Robots-Tag"] = "noindex"
    return r


STOP = {"and", "the", "for", "from", "with", "usaid"}


def any_word(q, col="name"):
    """SQL for "the column holds any word of the query" (country and sector names), and its arguments."""
    ws = [w for w in re.findall(r"[\w'-]+", q.lower(), re.U) if len(w) >= 3 and w not in STOP][:6]
    like = ["%" + w.replace("%", "").replace("_", "") + "%" for w in ws]
    return "(" + " or ".join([f"{col} like ?"] * len(like)) + ")" if like else "0", like


@app.route("/search.json")
def search_json():
    q = (request.args.get("q") or "").strip()[:200]
    w, a = any_word(q)
    res = [dict(title=r["name"], url=url_for("country", slug=r["slug"]), note="Country · commitment and capacity scores, roadmap PDFs")
           for r in db().execute(f"select slug, name from countries where {w} order by name", a)]
    res += [dict(title=r["name"], url=url_for("metrics"), note="Indicator behind the scores")
            for r in db().execute(f"select distinct name from metrics where {w} order by name", a)]
    return found(q, len(res), res[:5], url_for("home"))


@app.errorhandler(404)
def nf(e):
    return render_template("rm_404.html"), 404
