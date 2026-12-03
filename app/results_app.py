"""USAID Dollars to Results, rebuilt: spending and results by country and sector, fiscal years 2014-2023.
Flask + SQLite (dtr.db from tools/results.py). Served under a path prefix (X-Forwarded-Prefix)."""
import os, re, sqlite3, threading
from flask import Flask, render_template, request, abort, send_file, jsonify, url_for
from markupsafe import Markup
import rebuilt_strip  # the shared "USAID, Rebuilt" bar; owned by the usaid-rebuilt repo, do not edit the copy here

DATA = os.environ.get("DTR_DATA", "/Volumes/8tb-ext/data/usaid-results")
DB = os.path.join(DATA, "dtr.db")
WB = "https://web.archive.org/web/"
app = Flask(__name__, template_folder="templates")
app.jinja_env.globals.update(rebuilt_css=Markup(rebuilt_strip.css_tag()), rebuilt_strip=Markup(rebuilt_strip.html("usaid-results")))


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


def fys():
    return [r[0] for r in db().execute("select distinct fy from disb order by fy")]


@app.template_filter("usd")
def usd(x):
    if x is None:
        return ""
    for u, f in (("billion", 1e9), ("million", 1e6)):
        if abs(x) >= f:
            return f"${x / f:,.1f} {u}"
    return f"${x:,.0f}"


@app.template_filter("num")
def num(x):
    if x is None:
        return ""
    return f"{x:,.0f}" if float(x).is_integer() or abs(x) >= 100 else f"{x:,.2f}"


MO = ["", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


@app.template_filter("d")
def fmt_ts(ts):
    return f"{MO[int(ts[4:6])]} {int(ts[6:8])}, {ts[:4]}" if ts and len(ts) >= 8 else ""


app.jinja_env.globals.update(fys=fys, WB=WB)


def bars(rows, key="fy", val="total"):
    m = max([r[val] or 0 for r in rows] or [1]) or 1
    return [(r[key], r[val], (r[val] or 0) / m * 100) for r in rows]


@app.route("/")
def home():
    ys = fys()
    year = request.args.get("fy", type=int) or ys[-1]
    by_year = db().execute("select fy, sum(amount) total, count(distinct country_id) n from disb group by fy order by fy").fetchall()
    nres = dict(db().execute("select fy, count(*) from results group by fy").fetchall())
    top = db().execute("select c.alpha3, c.name, sum(d.amount) total from disb d join countries c on c.id=d.country_id "
                       "where fy=? group by 1,2 order by total desc limit 25", (year,)).fetchall()
    sectors = db().execute("select s.id, s.name, sum(d.amount) total from disb d join sectors s on s.id=d.sector_id "
                           "where fy=? group by 1,2 order by total desc", (year,)).fetchall()
    files = db().execute("select f.*, s.url, s.ts from files f join src s on s.name=f.src order by f.name").fetchall()
    return render_template("rs_home.html", year=year, by_year=bars(by_year), nres=nres, top=bars(top, "name"),
                           top_rows=top, sectors=sectors, files=files)


@app.route("/countries")
def countries():
    rows = db().execute("select c.*, (select sum(amount) from disb d where d.country_id=c.id) total from countries c "
                        "where exists (select 1 from disb d where d.country_id=c.id) order by name").fetchall()
    return render_template("rs_countries.html", rows=rows)


@app.route("/country/<a3>")
def country(a3):
    c = db().execute("select * from countries where alpha3=?", (a3.upper(),)).fetchone()
    if not c:
        abort(404)
    by_year = db().execute("select fy, sum(amount) total from disb where country_id=? group by fy order by fy", (c["id"],)).fetchall()
    ys = [r["fy"] for r in by_year] or fys()
    year = request.args.get("fy", type=int) or ys[-1]
    sec = db().execute("select s.id, s.name, sum(amount) total from disb d join sectors s on s.id=d.sector_id "
                       "where country_id=? and fy=? group by 1,2 order by total desc", (c["id"], year)).fetchall()
    res = db().execute("select r.*, s.name sector from results r join sectors s on s.id=r.sector_id where country_id=? and fy=? "
                       "order by s.name, r.name", (c["id"], year)).fetchall()
    return render_template("rs_country.html", c=c, year=year, ys=ys, by_year=bars(by_year), sec=bars(sec, "name"),
                           sec_rows=sec, res=res)


@app.route("/sector/<int:sid>")
def sector(sid):
    s = db().execute("select * from sectors where id=?", (sid,)).fetchone()
    if not s:
        abort(404)
    by_year = db().execute("select fy, sum(amount) total from disb where sector_id=? group by fy order by fy", (sid,)).fetchall()
    ys = [r["fy"] for r in by_year] or fys()
    year = request.args.get("fy", type=int) or ys[-1]
    top = db().execute("select c.alpha3, c.name, sum(amount) total from disb d join countries c on c.id=d.country_id "
                       "where sector_id=? and fy=? group by 1,2 order by total desc limit 30", (sid, year)).fetchall()
    res = db().execute("select name, count(*) n, sum(value) total, max(can_sum) agg from (select r.name, r.value, 1 can_sum "
                       "from results r where sector_id=? and fy=?) group by name order by n desc", (sid, year)).fetchall()
    return render_template("rs_sector.html", s=s, year=year, ys=ys, by_year=bars(by_year), top=bars(top, "name"), top_rows=top, res=res)


@app.route("/file/<name>")
def file(name):
    f = db().execute("select * from files where name=?", (name,)).fetchone()
    if not f:
        abort(404)
    return send_file(os.path.join(DATA, f["path"]), as_attachment=True, download_name=f["name"])


@app.route("/about")
def about():
    src = db().execute("select * from src order by name").fetchall()
    return render_template("rs_about.html", src=src)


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
    res = [dict(title=r["name"], url=url_for("country", a3=r["alpha3"]), note="Country · spending and reported results by year")
           for r in db().execute(f"select name, alpha3 from countries c where {w} and exists "
                                 "(select 1 from disb d where d.country_id=c.id) order by name", a)]
    res += [dict(title=r["name"], url=url_for("sector", sid=r["id"]), note="Sector · spending and reported results by year")
            for r in db().execute(f"select id, name from sectors s where {w} and exists "
                                  "(select 1 from disb d where d.sector_id=s.id) order by name", a)]
    return found(q, len(res), res[:5], url_for("countries"))


@app.errorhandler(404)
def nf(e):
    return render_template("rs_404.html"), 404
