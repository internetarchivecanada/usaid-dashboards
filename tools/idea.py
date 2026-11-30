"""USAID IDEA (idea.usaid.gov, International Data and Economic Analysis), rebuilt from Wayback Machine captures.

IDEA's country dashboards and query tool fetched their numbers from the site's own data service as you used them,
so the Wayback Machine holds only the data responses that a visitor's browser happened to request while a capture
was made. What it does hold:
  - the indicator catalogue: every data library ("data domain"), its series with definitions, sources and notes
  - the country list with profile facts (region, income group, capital, languages, land size comparison)
  - the country data that was saved: a few country dashboards, one full country download, a few sector views
  - IDEA's own reports: country fact sheets, country snapshots, trend reports and analytical briefers (/prepared/)
  - files from the earlier idea.usaid.gov (2011-2015), when the address belonged to USAID's Office of Innovation
    and Development Alliances

    python3 tools/idea.py inventory   # src/cdx_idea.txt -> $IDEA_DATA/idea.db (q: files to copy)
    python3 tools/idea.py copy        # copy everything queued (complete-file check, other captures if cut off)
    python3 tools/idea.py build       # -> catalogue, countries, country values, documents tables
    python3 tools/idea.py status
"""
import collections, csv, gzip, hashlib, io, json, os, re, sqlite3, sys, time, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SRC = os.path.join(ROOT, "src")
DATA = os.environ.get("IDEA_DATA", "/Volumes/8tb-ext/data/usaid-idea")
UA = "WaybackMachineLabs-USAID-idea-rebuild/1.0"
CUTOFF = "20250331235959"
MiB = 1 << 20

DOC_EXT = (".pdf", ".xls", ".xlsx", ".xlsm", ".doc", ".docx", ".ppt", ".pptx", ".csv", ".zip")
DATA_PAT = re.compile(r"^/(data_versions/\d+/(countries/[\w.]+|data_domains(/\d+/[\w.]+)?)"
                      r"|v0/(data_domains/\d+/(countries/\d+(/sectors|/download\.csv)?|metadata_download\.csv)|countries/\d+/sectors/\d+)"
                      r"|country_dashboard/metadata_download\.csv|series/(sources_list|sources_all|sources|subsectors)(\.json)?"
                      r"|sectors/?|subsectors(\.json|/\d+/series|/)?|data_domains/\d+/sectors\.json"
                      r"|women-e3-api/[\w./]+|women-e3/download_data|esdb/results\.json)$")


def log(*a):
    print(time.strftime("%F %T"), *a, flush=True)


def conn():
    os.makedirs(DATA, exist_ok=True)
    c = sqlite3.connect(os.path.join(DATA, "idea.db"), timeout=120)
    if sys.argv[1:2] != ["build"]:
        c.execute("pragma journal_mode=wal")
    c.executescript("""
    create table if not exists q (key text primary key, kind text, url text, ts text, mime text, status text default 'todo',
        path text, size int, got_ts text, note text, err text, updated real);
    """)
    return c


def inventory():
    best = {}
    for line in open(os.path.join(SRC, "cdx_idea.txt"), encoding="utf-8", errors="replace"):
        p = line.rstrip("\n").split(" ")
        if len(p) != 7 or p[4] != "200" or p[1] > CUTOFF:
            continue
        k, ts, url, mime, _, dig, ln = p
        path = urllib.parse.unquote(k.split(")", 1)[1]) if ")" in k else ""
        bare = path.split("?", 1)[0].lower()
        if DATA_PAT.match(bare) and not mime.startswith("text/html"):
            kind, key = "data", f"{k}@{dig}"   # keep every distinct saved version of each data response
        elif bare.endswith(DOC_EXT) and not mime.startswith("text/html"):
            kind, key = "doc", k
        else:
            continue
        if key not in best or ts > best[key][0]:
            best[key] = (ts, url, kind, mime)
    c = conn()
    n = collections.Counter()
    for key, (ts, url, kind, mime) in best.items():
        h = hashlib.sha1(key.encode()).hexdigest()
        ext = os.path.splitext(urllib.parse.urlsplit(url).path)[1].lower()[:6] if kind == "doc" else ".data"
        c.execute("insert or ignore into q(key,kind,url,ts,mime,path) values (?,?,?,?,?,?)",
                  (key, kind, url, ts, mime, f"raw/{h[:2]}/{h}{ext}"))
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


def complete(b, url):
    """A copy is complete unless it is exactly 1 MiB (the Common Crawl cut-off) or a PDF with no end marker."""
    if len(b) == MiB:
        return False
    if url.lower().split("?")[0].endswith(".pdf"):
        return b[:4] == b"%PDF" and b"%%EOF" in b[-4096:]
    return True


def others(url, have):
    """Other saved versions of the same address, most-saved version first, then newest."""
    qs = urllib.parse.urlencode({"url": re.sub(r"^https?://", "", url), "fl": "timestamp,digest", "filter": "statuscode:200", "to": CUTOFF})
    rows = [l.split() for l in urllib.request.urlopen(urllib.request.Request(
        "https://web.archive.org/cdx/search/cdx?" + qs, headers={"User-Agent": UA}), timeout=120).read().decode().splitlines() if l.strip()]
    rows = [r for r in rows if len(r) == 2 and r[0] != have]
    n = collections.Counter(r[1] for r in rows)
    seen, out = set(), []
    for ts, dig in sorted(rows, key=lambda r: (-n[r[1]], -int(r[0]))):
        if dig not in seen:
            seen.add(dig)
            out.append(ts)
    return out


def one(row):
    key, url, ts, path = row
    c = conn()
    note = None
    try:
        b = fetch(ts, url)
        if not complete(b, url):
            note = f"capture {ts} incomplete ({len(b)} bytes)"
            for alt in others(url, ts)[:6]:
                try:
                    b2 = fetch(alt, url)
                except Exception:
                    continue
                if complete(b2, url):
                    b, ts, note = b2, alt, note + f"; used complete capture {alt}"
                    break
            else:
                note += "; no complete capture, kept it"
        full = os.path.join(DATA, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full + ".part", "wb") as f:
            f.write(b)
        os.replace(full + ".part", full)
        c.execute("update q set status='done', size=?, got_ts=?, note=?, err=null, updated=? where key=?",
                  (len(b), ts, note, time.time(), key))
    except Exception as e:
        c.execute("update q set status='failed', err=?, updated=? where key=?", (f"{type(e).__name__}: {e}"[:200], time.time(), key))
    c.commit()
    c.close()


def copy():
    c = conn()
    rows = c.execute("select key, url, ts, path from q where status in ('todo','failed') order by kind='data' desc").fetchall()
    log(len(rows), "to copy")
    with ThreadPoolExecutor(4) as ex:
        for i, _ in enumerate(ex.map(one, rows), 1):
            if i % 100 == 0:
                log("copied", i)
    status()


# ---------------------------------------------------------------- build

def num(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def load(c, pattern):
    """Saved data responses whose address matches pattern, oldest first: (url, got_ts, parsed JSON or text)."""
    out = []
    for url, ts, path in c.execute("select url, got_ts, path from q where kind='data' and status='done' order by got_ts"):
        bare = urllib.parse.unquote(urllib.parse.urlsplit(url).path)
        if not re.search(pattern, bare):
            continue
        raw = open(os.path.join(DATA, path), "rb").read().decode("utf-8", "replace")
        try:
            out.append((url, ts, json.loads(raw)))
        except ValueError:
            out.append((url, ts, raw))
    return out


DOC_GROUPS = [
    ("/prepared/factsheets/", "Country fact sheets"),
    ("/prepared/snapshots/", "EADS snapshots"),
    ("/prepared/trends reports/", "Regional trend reports"),
    ("/prepared/analytical briefers/", "EADS analytical briefs"),
    ("/prepared/", "Other IDEA files"),
    ("/documents/", "Other IDEA files"),
    ("/country_dashboard/", "Other IDEA files"),
    ("/v0/", "Other IDEA files"),
    ("/sites/", "Earlier site: Office of Innovation and Development Alliances"),
]


def doc_group(path):
    p = path.lower()
    for pre, name in DOC_GROUPS:
        if p.startswith(pre):
            return name
    return "Other IDEA files"


SKIP = re.compile(r"^(snapshots?|analytical brief|usaid|eads|economic analysis|and data|data services|services \(eads\)|introduction|"
                  r"economic overview|from the american people|no\.? ?\d+|page \d+|[\d\s,./-]+)$", re.I)


def pdf_title(full):
    """A report's own title: the PDF's Title field when it is a real title, else its first capitalised heading."""
    import subprocess
    env = dict(os.environ, PATH="/opt/homebrew/bin:/usr/bin:/bin")
    try:
        info = subprocess.run(["pdfinfo", full], capture_output=True, text=True, timeout=30, env=env).stdout
        t = next((l.split(":", 1)[1].strip() for l in info.splitlines() if l.startswith("Title:")), "")
        if len(t) > 8 and not re.match(r"(microsoft|untitled|slide|document\d*$)", t, re.I) and not re.search(r"\.(docx?|indd|pdf|xlsx?)$", t, re.I):
            return t
        text = subprocess.run(["pdftotext", "-f", "1", "-l", "1", full, "-"], capture_output=True, text=True, timeout=30, env=env).stdout
    except Exception:
        return None
    heads = []
    for l in (x.strip() for x in text.splitlines()):
        if not l:
            if heads:
                break
            continue
        letters = [ch for ch in l if ch.isalpha()]
        if len(l) >= 6 and letters and sum(ch.isupper() for ch in letters) / len(letters) > 0.8 and not SKIP.match(l):
            heads.append(l)
            if len(heads) == 2:
                break
        elif heads:
            break
    return " · ".join(heads).title() if heads else None


def build():
    c = conn()
    c.executescript("""
    drop table if exists domains; drop table if exists series; drop table if exists countries; drop table if exists profiles;
    drop table if exists cvalues; drop table if exists docs; drop table if exists meta;
    create table domains (id int primary key, name text, description text, version int, ts text);
    create table series (domain_id int, id int, name text, definition text, source text, citation text, notes text,
        relevance text, last_update text, version int, ts text, primary key (domain_id, id));
    create table countries (id int primary key, name text, a2 text, a3 text, region text, income_group text, ts text);
    create table profiles (country_id int primary key, json text, ts text, url text);
    create table cvalues (country_id int, series_id int, series text, sector text, year int, value real, comparison text,
        comparison_value real, ts text, url text);
    create index cv on cvalues(country_id);
    create table docs (path text primary key, title text, grp text, ext text, size int, ts text, url text, file text, note text,
        subtitle text);
    create table meta (k text primary key, v text);
    """)
    # countries: the newest saved full list; region and income group names from the newest saved lookups
    regions, incomes = {}, {}
    for _, ts, d in load(c, r"/countries/regions\.json$"):
        if isinstance(d, dict):
            for r in d.get("regions", []):
                regions[r["id"]] = r["name"]
    for _, ts, d in load(c, r"/countries/income_groups\.json$"):
        if isinstance(d, dict):
            for r in d.get("income_groups", []):
                incomes[r["id"]] = r["name"]
    for _, ts, d in load(c, r"/data_versions/\d+/countries/all\.json$"):
        if isinstance(d, dict):
            for x in d.get("countries", []):
                c.execute("insert or replace into countries values (?,?,?,?,?,?,?)", (x["id"], x["name"], x.get("iso_alpha_2"),
                          x.get("iso_alpha_3"), regions.get(x.get("region_id")), incomes.get(x.get("income_group_id")), ts))
    # data libraries and their series: newest saved version of each
    for url, ts, d in load(c, r"/data_versions/\d+/data_domains$"):
        v = int(re.search(r"data_versions/(\d+)", url).group(1))
        for x in (d.get("data_domains", []) if isinstance(d, dict) else []):
            c.execute("insert or replace into domains values (?,?,?,?,?)", (x["id"], x["name"], x.get("description"), v, ts))
    for url, ts, d in load(c, r"/data_versions/\d+/data_domains/\d+/series\.json$"):
        m = re.search(r"data_versions/(\d+)/data_domains/(\d+)", url)
        v, dom = int(m.group(1)), int(m.group(2))
        old = c.execute("select max(version) from series where domain_id=?", (dom,)).fetchone()[0]
        if old and old > v:
            continue
        c.execute("delete from series where domain_id=?", (dom,))
        for x in (d.get("series", []) if isinstance(d, dict) else []):
            c.execute("insert or replace into series values (?,?,?,?,?,?,?,?,?,?,?)", (dom, x["id"], x.get("name"), x.get("definition"),
                      x.get("source_name"), x.get("source_citation"), x.get("methodological_notes"), x.get("relevance"), None, v, ts))
    for dom, v, ts in c.execute("select domain_id, max(version), max(ts) from series group by 1").fetchall():
        c.execute("update domains set version=?, ts=? where id=?", (v, ts, dom))
    for url, ts, d in load(c, r"metadata_download\.csv$"):
        if isinstance(d, str):
            for r in csv.DictReader(io.StringIO(d)):
                c.execute("update series set last_update=coalesce(last_update, ?), relevance=coalesce(relevance, ?) where id=?",
                          (r.get("last_update"), r.get("relevance") or None, num(r.get("series_id"))))
    # country data that was saved
    for url, ts, d in load(c, r"^/v0/data_domains/\d+/countries/\d+$"):
        cid = int(url.rstrip("/").rsplit("/", 1)[1])
        if isinstance(d, dict):
            c.execute("insert or replace into profiles values (?,?,?,?)", (cid, json.dumps(d), ts, url))
    for url, ts, d in load(c, r"^/v0/data_domains/\d+/countries/\d+/sectors$"):
        cid = int(re.search(r"countries/(\d+)", url).group(1))
        comp = (urllib.parse.parse_qs(urllib.parse.urlsplit(url).query).get("comparisonGroup") or [""])[0]
        c.execute("delete from cvalues where country_id=? and url like '%/sectors?%'", (cid,))
        for s in (d.get("sectors", []) if isinstance(d, dict) else []):
            for x in s.get("series_collection", []):
                c.execute("insert into cvalues values (?,?,?,?,?,?,?,?,?,?)", (cid, x.get("series_id"), x.get("name"), s.get("title"),
                          x.get("year"), num(x.get("value")), comp or None, num(x.get("average")), ts, url))
    for url, ts, d in load(c, r"^/v0/countries/\d+/sectors/\d+$"):
        if not isinstance(d, dict):
            continue
        cid = d.get("country_id")
        c.execute("delete from cvalues where url=?", (url,))
        for x in d.get("series_data", []):
            if x.get("country_value") is not None:
                c.execute("insert into cvalues values (?,?,?,?,?,?,?,?,?,?)", (cid, num(x.get("series_id")), x.get("name"),
                          d.get("sector_name"), num(x.get("year")), num(x.get("country_value")), "regional",
                          num(x.get("regional_average")), ts, url))
    for url, ts, d in load(c, r"/countries/\d+/download\.csv$"):
        if not isinstance(d, str):
            continue
        cid = int(re.search(r"countries/(\d+)", url).group(1))
        c.execute("delete from cvalues where country_id=? and url=?", (cid, url))
        for r in csv.DictReader(io.StringIO(d)):
            c.execute("insert into cvalues values (?,?,?,?,?,?,?,?,?,?)", (cid, num(r.get("series_id")), r.get("series_name"),
                      r.get("sector_name"), num(r.get("year")), num(r.get("country_value")), "income group",
                      num(r.get("income_group_average")), ts, url))
    # documents
    for url, ts, path, size, note in c.execute("select url, got_ts, path, size, note from q where kind='doc' and status='done'").fetchall():
        p = urllib.parse.unquote(urllib.parse.urlsplit(url).path)
        name = p.rsplit("/", 1)[-1]
        title = re.sub(r"[_]+", " ", os.path.splitext(name)[0]).strip()
        grp, ext = doc_group(p), os.path.splitext(name)[1].lower().lstrip(".")
        y = re.search(r"/trends reports/(\d{4})/", p.lower())
        if y:
            title = f"{title} ({y.group(1)})"
        sub = pdf_title(os.path.join(DATA, path)) if ext == "pdf" and grp != "Country fact sheets" else None
        c.execute("insert or replace into docs values (?,?,?,?,?,?,?,?,?,?)", (p, title, grp, ext, size, ts, url, path, note, sub))
    c.execute("insert or replace into meta values ('built', ?)", (time.strftime("%F %T"),))
    c.commit()
    c.execute("pragma journal_mode=delete")   # the site opens the database read-only; leave no write-ahead log behind
    for t in ("domains", "series", "countries", "profiles", "cvalues", "docs"):
        print(t, c.execute(f"select count(*) from {t}").fetchone()[0])
    print(c.execute("select grp, count(*) from docs group by 1").fetchall())
    print("countries with saved values:", c.execute("select count(distinct country_id) from cvalues").fetchone()[0])


def status():
    c = conn()
    print(c.execute("select kind, status, count(*), sum(size) from q group by 1,2").fetchall())
    print("swapped to complete capture:", c.execute("select count(*) from q where note like '%used complete%'").fetchone()[0],
          "still incomplete:", c.execute("select count(*) from q where note like '%kept it%'").fetchone()[0])


if __name__ == "__main__":
    {"inventory": inventory, "copy": copy, "build": build, "status": status}[sys.argv[1]]()
