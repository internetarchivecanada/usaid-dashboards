"""USAID IDEA (International Data and Economic Analysis), rebuilt: the indicator catalogue, country facts, the country
data that was saved, and IDEA's reports. Flask + SQLite (idea.db from tools/idea.py). Served under a path prefix."""
import os, re, sqlite3, threading
from flask import Flask, render_template, request, abort, send_file, jsonify, url_for
from markupsafe import Markup
import rebuilt_strip  # the shared "USAID, Rebuilt" bar; owned by the usaid-rebuilt repo, do not edit the copy here

DATA = os.environ.get("IDEA_DATA", "/Volumes/8tb-ext/data/usaid-idea")
DB = os.path.join(DATA, "idea.db")
WB = "https://web.archive.org/web/"
app = Flask(__name__, template_folder="templates")
app.jinja_env.globals.update(rebuilt_css=Markup(rebuilt_strip.css_tag()), rebuilt_strip=Markup(rebuilt_strip.html("usaid-idea")))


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


MO = ["", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


@app.template_filter("d")
def fmt_ts(ts):
    return f"{MO[int(ts[4:6])]} {int(ts[6:8])}, {ts[:4]}" if ts and len(ts) >= 8 else ""


@app.template_filter("v")
def fmt_val(x):
    if x is None:
        return ""
    return f"{x:,.0f}" if abs(x) >= 1000 else (f"{x:.3g}" if abs(x) < 10 else f"{x:,.1f}")


@app.template_filter("size")
def fmt_size(n):
    if not n:
        return ""
    for u, f in (("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if n >= f:
            return f"{n / f:.1f} {u}"
    return f"{n} bytes"


def ckey(c):
    """A country's address key: its three-letter code, or IDEA's number when it has none."""
    return c["a3"] or str(c["id"])


@app.template_filter("comp")
def fmt_comp(x):
    return {"region": "regional", "": ""}.get(x or "", x)


@app.template_filter("title_")
def fmt_title(t):
    """File names as titles: 'mozambique' -> 'Mozambique', 'cote-d-ivoire' -> 'Cote D Ivoire'."""
    t = (t or "").replace("-", " ").replace("%20", " ").strip()
    return t[:1].upper() + t[1:] if t and not t.islower() else t.title()


app.jinja_env.globals.update(WB=WB, ckey=ckey)


def docs_for(name):
    """Fact sheets whose file name carries the country's name."""
    words = re.sub(r"[^a-z]+", " ", name.lower()).split()
    if not words:
        return []
    rows = db().execute("select * from docs where grp='Country fact sheets' order by ts desc").fetchall()
    key = " ".join(words)
    return [r for r in rows if key in " ".join(re.sub(r"[^a-z]+", " ", r["title"].lower()).split())]


@app.route("/")
def home():
    n = {t: db().execute(f"select count(*) from {t}").fetchone()[0] for t in ("series", "countries", "docs")}
    n["series_distinct"] = db().execute("select count(distinct id) from series").fetchone()[0]
    n["with_values"] = db().execute("select count(distinct country_id) from cvalues").fetchone()[0]
    domains = db().execute("select d.*, (select count(*) from series s where s.domain_id=d.id) n from domains d order by n desc").fetchall()
    groups = db().execute("select grp, count(*) n from docs group by grp order by n desc").fetchall()
    return render_template("id_home.html", n=n, domains=domains, groups=groups)


@app.route("/indicators")
def indicators():
    dom = request.args.get("library", type=int)
    q = (request.args.get("q") or "").strip()
    domains = db().execute("select d.*, (select count(*) from series s where s.domain_id=d.id) n from domains d where n>0 order by n desc").fetchall()
    if not dom and domains:
        dom = domains[0]["id"]
    sql, args = "select * from series where domain_id=?", [dom]
    if q:
        sql += " and (name like ? or definition like ? or source like ?)"
        args += [f"%{q}%"] * 3
    rows = db().execute(sql + " order by name", args).fetchall()
    d = db().execute("select * from domains where id=?", (dom,)).fetchone()
    return render_template("id_indicators.html", rows=rows, domains=domains, dom=d, q=q)


@app.route("/indicator/<int:sid>")
def indicator(sid):
    rows = db().execute("select s.*, d.name dname from series s join domains d on d.id=s.domain_id where s.id=? order by s.version desc", (sid,)).fetchall()
    if not rows:
        abort(404)
    vals = db().execute("select v.*, c.name cname, c.a3, c.id cid from cvalues v join countries c on c.id=v.country_id where series_id=? "
                        "order by c.name, year", (sid,)).fetchall()
    return render_template("id_indicator.html", s=rows[0], libs=[r["dname"] for r in rows], vals=vals)


@app.route("/countries")
def countries():
    rows = db().execute("select c.*, (select count(*) from cvalues v where v.country_id=c.id) nv from countries c order by name").fetchall()
    return render_template("id_countries.html", rows=rows)


@app.route("/country/<a3>")
def country(a3):
    c = db().execute("select * from countries where a3=? or (a3 is null and cast(id as text)=?)", (a3.upper(), a3)).fetchone()
    if not c:
        abort(404)
    vals = db().execute("select * from cvalues where country_id=? order by sector, series, year", (c["id"],)).fetchall()
    table, seen = {}, set()
    for v in vals:
        k = (v["series_id"], v["series"], v["year"], v["value"])
        if k in seen:   # the same value saved in two responses
            continue
        seen.add(k)
        table.setdefault(v["sector"] or "", {}).setdefault((v["series_id"], v["series"]), []).append(v)
    caps = sorted({(v["ts"], v["url"]) for v in vals})
    import json
    prof = db().execute("select * from profiles where country_id=?", (c["id"],)).fetchone()
    facts = []
    if prof:
        p = json.loads(prof["json"])
        for k, label in (("capital", "Capital"), ("languages", "Languages"), ("land_size_comparison", "Land size"),
                         ("population", "Population"), ("religions", "Religions")):
            x = p.get(k)
            if isinstance(x, dict):
                x = x.get("name") or x.get("value")
            if x:
                facts.append((label, x))
    return render_template("id_country.html", c=c, table=table, caps=caps, facts=facts, prof=prof, docs=docs_for(c["name"]))


@app.route("/reports")
def reports():
    rows = db().execute("select * from docs order by grp, title").fetchall()
    by = {}
    for r in rows:
        by.setdefault(r["grp"], []).append(r)
    order = ["Country fact sheets", "Regional trend reports", "EADS analytical briefs", "EADS snapshots", "Other IDEA files"]
    groups = [(g, by[g]) for g in order if g in by] + [(g, v) for g, v in by.items() if g not in order]
    return render_template("id_reports.html", groups=groups)


@app.route("/file/<path:p>")
def file(p):
    r = db().execute("select * from docs where path=?", ("/" + p,)).fetchone()
    if not r:
        abort(404)
    return send_file(os.path.join(DATA, r["file"]), download_name=r["path"].rsplit("/", 1)[-1],
                     as_attachment=r["ext"] != "pdf", max_age=86400 * 7)


@app.route("/about")
def about():
    built = db().execute("select v from meta where k='built'").fetchone()
    n = {"docs": db().execute("select count(*) from docs").fetchone()[0],
         "swapped": db().execute("select count(*) from q where note like '%used complete%'").fetchone()[0],
         "kept": db().execute("select count(*) from q where note like '%kept it%'").fetchone()[0],
         "failed": db().execute("select count(*) from q where status='failed'").fetchone()[0],
         "data": db().execute("select count(*) from q where kind='data' and status='done'").fetchone()[0],
         "with_values": db().execute("select count(distinct country_id) from cvalues").fetchone()[0],
         "versions": db().execute("select min(ts), max(ts) from domains").fetchone()}
    return render_template("id_about.html", n=n, built=built[0] if built else "")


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
    res = [dict(title=r["name"], url=url_for("country", a3=ckey(r)), note="Country · facts and saved indicator values")
           for r in db().execute(f"select * from countries where {w} order by name", a)]
    # Reports and indicators: every word of the query has to be in the title or name.
    ws = [x for x in re.findall(r"[\w'-]+", q, re.U) if len(x) >= 2][:6]
    like = ["%" + x.replace("%", "").replace("_", "") + "%" for x in ws]
    if like:
        res += [dict(title=fmt_title(r["title"]) or r["path"], url=url_for("file", p=r["path"][1:]), note="Report or file · " + (r["grp"] or ""))
                for r in db().execute("select path, title, grp from docs where " + " and ".join(["title like ?"] * len(like))
                                      + " order by title limit 200", like)]
        res += [dict(title=r["name"], url=url_for("indicator", sid=r["id"]), note="Indicator · " + (r["source"] or "definition and source"))
                for r in db().execute("select id, name, min(source) source from series where " + " and ".join(["name like ?"] * len(like))
                                      + " group by id order by name limit 2000", like)]
    return found(q, len(res), res[:5], url_for("home"))


@app.errorhandler(404)
def nf(e):
    return render_template("id_404.html"), 404
