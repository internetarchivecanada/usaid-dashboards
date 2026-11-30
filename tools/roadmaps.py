"""USAID Country Roadmaps (roadmaps.usaid.gov), rebuilt from Wayback Machine captures.

The site was a single-page app: every address answered with the same HTML shell, and the data was compiled into its
JavaScript bundle as JSON. So we rebuild from two things the Wayback Machine saved:
  - the country roadmap PDFs (docs/roadmaps/usaid_fy_<year>_<country>_country_roadmap_<language>.pdf) and guides
  - every saved version of the data bundle, whose JSON modules hold the countries, the metric definitions, each
    country's commitment and capacity scores, and every indicator's yearly values

    python3 tools/roadmaps.py inventory   # src/cdx_roadmaps.txt -> $RM_DATA/rm.db (q: files to copy)
    python3 tools/roadmaps.py copy        # copy PDFs and bundles (complete-file check)
    python3 tools/roadmaps.py extract     # bundles -> releases, countries, metrics, scores, indicator values
    python3 tools/roadmaps.py status
"""
import collections, gzip, hashlib, json, os, re, sqlite3, sys, time, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SRC = os.path.join(ROOT, "src")
DATA = os.environ.get("RM_DATA", "/Volumes/8tb-ext/data/usaid-roadmaps")
UA = "WaybackMachineLabs-USAID-roadmaps-rebuild/1.0"
CUTOFF = "20250331235959"
MiB = 1 << 20
LANGS = {"en_us": "English", "es_es": "Spanish", "fr_fr": "French", "ar_sa": "Arabic", "ru_ru": "Russian",
         "pt_br": "Portuguese", "pt_pt": "Portuguese"}


def log(*a):
    print(time.strftime("%F %T"), *a, flush=True)


def conn():
    os.makedirs(DATA, exist_ok=True)
    c = sqlite3.connect(os.path.join(DATA, "rm.db"), timeout=120)
    c.execute("pragma journal_mode=wal")
    c.executescript("""
    create table if not exists q (urlkey text primary key, kind text, url text, ts text, fy int, country text, lang text,
        status text default 'todo', path text, size int, got_ts text, note text, err text, updated real);
    create table if not exists releases (bundle text primary key, ts text, year int, n_countries int, n_indicators int);
    create table if not exists countries (slug text primary key, id int, name text, code text);
    create table if not exists scores (year int, country_id int, commitment real, capacity real, primary key (year, country_id));
    create table if not exists metrics (year int, type text, category text, indicator_id int, name text, description text,
        source text, primary key (year, type, category, name));
    create table if not exists ivalues (year int, type text, category text, indicator text, country_id int, y int, value real);
    create index if not exists iv on ivalues(year, country_id);
    create table if not exists extras (year int, name text, json text, primary key (year, name));
    """)
    return c


def inventory():
    best = {}
    for line in open(os.path.join(SRC, "cdx_roadmaps.txt"), encoding="utf-8", errors="replace"):
        p = line.rstrip("\n").split(" ")
        if len(p) != 7 or p[4] != "200" or p[1] > CUTOFF:
            continue
        k, ts, url, mime, _, dig, ln = p
        path = k.split(")", 1)[1]
        is_pdf = path.endswith(".pdf") and mime == "application/pdf"
        is_bundle = re.fullmatch(r"/assets/[\w.]+\.js", path) and ln.isdigit() and int(ln) > 1_000_000
        if not (is_pdf or is_bundle):
            continue
        key = k if is_pdf else f"{k}@{dig}"   # keep every distinct version of each data bundle
        if key not in best or ts > best[key][0]:
            best[key] = (ts, url, "pdf" if is_pdf else "bundle")
    c = conn()
    n = collections.Counter()
    for key, (ts, url, kind) in best.items():
        fy = country = lang = None
        m = re.search(r"usaid_fy_(\d{4})_(.+?)_country_roadmap(?:_([a-z]{2}_[a-z]{2}))?\.pdf$", url.lower())
        if m:
            fy, country, lang = int(m.group(1)), m.group(2), m.group(3) or "en_us"
        h = hashlib.sha1(key.encode()).hexdigest()
        c.execute("insert or ignore into q(urlkey,kind,url,ts,fy,country,lang,path) values (?,?,?,?,?,?,?,?)",
                  (key, kind, url, ts, fy, country, lang, f"raw/{h[:2]}/{h}.{'pdf' if kind == 'pdf' else 'js'}"))
        n[kind] += 1
    c.commit()
    log("queued", dict(n))


def fetch(ts, url):
    req = urllib.request.Request(f"https://web.archive.org/web/{ts}id_/{url}", headers={"User-Agent": UA, "Accept-Encoding": "identity"})
    for i in range(6):
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                b = r.read()
            if b[:2] == b"\x1f\x8b":
                try:
                    b = gzip.decompress(b)
                except Exception:
                    pass
            return b
        except urllib.error.HTTPError as e:
            if e.code in (403, 404, 410):
                raise
            time.sleep(min(120, 10 * 2 ** i))
        except Exception:
            time.sleep(min(60, 5 * 2 ** i))
    raise IOError("failed after retries")


def complete(b, kind):
    if kind == "pdf":
        return b[:4] == b"%PDF" and b"%%EOF" in b[-4096:]
    return len(b) != MiB and not b[:200].lstrip().lower().startswith(b"<!doctype")


def others(url, have):
    qs = urllib.parse.urlencode({"url": re.sub(r"^https?://", "", url), "fl": "timestamp,digest", "filter": "statuscode:200", "to": CUTOFF})
    rows = [l.split() for l in urllib.request.urlopen(urllib.request.Request(
        "https://web.archive.org/cdx/search/cdx?" + qs, headers={"User-Agent": UA}), timeout=120).read().decode().splitlines() if l.strip()]
    n = collections.Counter(r[1] for r in rows if len(r) == 2)
    seen, out = set(), []
    for ts, dig in sorted((r for r in rows if len(r) == 2 and r[0] != have), key=lambda r: (-n[r[1]], r[0]), reverse=False):
        if dig not in seen:
            seen.add(dig)
            out.append(ts)
    return out


def one(row):
    key, kind, url, ts, path = row
    c = conn()
    note = None
    try:
        b = fetch(ts, url)
        if not complete(b, kind) and kind == "pdf":
            note = f"capture {ts} incomplete ({len(b)} bytes)"
            for alt in others(url, ts)[:5]:
                try:
                    b2 = fetch(alt, url)
                except Exception:
                    continue
                if complete(b2, kind):
                    b, ts, note = b2, alt, note + f"; used complete capture {alt}"
                    break
            else:
                note += "; no complete capture, kept it"
        full = os.path.join(DATA, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full + ".part", "wb") as f:
            f.write(b)
        os.replace(full + ".part", full)
        c.execute("update q set status='done', size=?, got_ts=?, note=?, err=null, updated=? where urlkey=?",
                  (len(b), ts, note, time.time(), key))
    except Exception as e:
        c.execute("update q set status='failed', err=?, updated=? where urlkey=?", (f"{type(e).__name__}: {e}"[:200], time.time(), key))
    c.commit()
    c.close()


def copy():
    c = conn()
    rows = c.execute("select urlkey, kind, url, ts, path from q where status='todo' order by kind='bundle' desc").fetchall()
    log(len(rows), "to copy")
    with ThreadPoolExecutor(6) as ex:
        for i, _ in enumerate(ex.map(one, rows), 1):
            if i % 250 == 0:
                log("copied", i)
    status()


MOD = re.compile(r"(\d+):(?:e|\w)=>\{\w\.exports=JSON\.parse\('((?:[^'\\]|\\.)*)'\)\}")


def modules(js):
    out = []
    for mid, body in MOD.findall(js):
        try:
            out.append(json.loads(re.sub(r"\\(.)", r"\1", body)))
        except ValueError:
            pass
    return out


def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def extract():
    """Each bundle version is one release of the site. Its 'year' module names the fiscal year; when two saved bundles
    carry the same year, the newest capture wins."""
    c = conn()
    by_year = {}
    for key, ts, path in c.execute("select urlkey, got_ts, path from q where kind='bundle' and status='done' order by got_ts"):
        js = open(os.path.join(DATA, path), encoding="utf-8", errors="replace").read()
        mods = modules(js)
        year = next((m["year"] for m in mods if isinstance(m, dict) and "year" in m and isinstance(m["year"], int)), None)
        if not year:
            continue
        by_year[year] = (key, ts, mods)
    for t in ("releases", "countries", "scores", "metrics", "ivalues", "extras"):
        c.execute(f"delete from {t}")
    for year, (key, ts, mods) in sorted(by_year.items()):
        nind = 0
        for m in mods:
            if isinstance(m, dict) and m and all(isinstance(v, dict) and "code" in v for v in list(m.values())[:5]):
                for slug, v in m.items():
                    c.execute("insert or replace into countries values (?,?,?,?)", (slug, v.get("id"), v.get("name"), v.get("code")))
            elif isinstance(m, list) and m and isinstance(m[0], dict) and "commitment_value" in m[0]:
                for r in m:
                    c.execute("insert or replace into scores values (?,?,?,?)",
                              (year, r["country_id"], num(r.get("commitment_value")), num(r.get("capacity_value"))))
            elif isinstance(m, list) and m and isinstance(m[0], dict) and "metric_categories" in m[0]:
                for met in m:
                    for cat in met["metric_categories"]:
                        for ind in cat.get("indicators", []):
                            c.execute("insert or replace into metrics values (?,?,?,?,?,?,?)",
                                      (year, met.get("metric_type"), cat.get("category_name"), ind.get("indicator_id"),
                                       ind.get("indicator_name"), ind.get("indicator_description"), ind.get("indicator_source_name")))
            elif isinstance(m, list) and m and isinstance(m[0], dict) and "series_categories" in m[0]:
                for ser in m:
                    for cat in ser["series_categories"]:
                        for ind in cat.get("indicators", []):
                            nind += 1
                            for cv in ind.get("indicator_values", []):
                                for v in cv.get("values", []):
                                    c.execute("insert into ivalues values (?,?,?,?,?,?,?)",
                                              (year, ser.get("series_type"), cat.get("category_name"), ind.get("indicator_name"),
                                               cv.get("country_id"), v.get("year"), num(v.get("value"))))
            elif isinstance(m, dict) and m.get("type") == "Topology":
                continue
            elif isinstance(m, dict):
                c.execute("insert or replace into extras values (?,?,?)", (year, ",".join(list(m)[:3]), json.dumps(m)))
        n = c.execute("select count(*) from scores where year=?", (year,)).fetchone()[0]
        c.execute("insert into releases values (?,?,?,?,?)", (key, ts, year, n, nind))
    c.commit()
    for r in c.execute("select year, ts, n_countries, n_indicators from releases order by year"):
        print(r)


def status():
    c = conn()
    print(c.execute("select kind, status, count(*), sum(size) from q group by 1,2").fetchall())
    print("PDFs swapped to complete capture:", c.execute("select count(*) from q where note like '%used complete%'").fetchone()[0],
          "still incomplete:", c.execute("select count(*) from q where note like '%kept it%'").fetchone()[0])
    print(c.execute("select fy, count(*) from q where kind='pdf' and fy is not null group by 1").fetchall())


if __name__ == "__main__":
    {"inventory": inventory, "copy": copy, "extract": extract, "status": status}[sys.argv[1]]()
