"""USAID Dollars to Results (results.usaid.gov), rebuilt from Wayback Machine captures.

The site loaded one JSON file per fiscal year (results/data/<year>.json): countries, sectors, disbursements by
country and sector, and the results USAID reported for each. All twelve (2013-2024) were saved on 2025-02-11; 2013
and 2024 hold no disbursements or results. Also saved: the full downloadable dataset (usaid-dtr-fulldataset.zip,
2025-01-29: d2r_complete_data.xlsx and NotesforDataUser.pdf).

    python3 tools/results.py build      # fetch the captures -> $DTR_DATA/dtr.db and files/
"""
import gzip, json, os, sqlite3, sys, time, urllib.request, zipfile, io

DATA = os.environ.get("DTR_DATA", "/Volumes/8tb-ext/data/usaid-results")
UA = "WaybackMachineLabs-USAID-results-rebuild/1.0"
YEAR_TS = "20250211115600"
FULL = ("20250129130510", "https://results.usaid.gov/usaid-dtr-fulldataset.zip")


def get(ts, url):
    req = urllib.request.Request(f"https://web.archive.org/web/{ts}id_/{url}", headers={"User-Agent": UA})
    for i in range(6):
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                b, final = r.read(), r.geturl()
            if b[:2] == b"\x1f\x8b":
                b = gzip.decompress(b)
            return b, final.split("/web/")[1].split("id_")[0]
        except Exception:
            time.sleep(5 * 2 ** i)
    raise IOError(url)


def build():
    os.makedirs(os.path.join(DATA, "files"), exist_ok=True)
    tmp = os.path.join(DATA, "dtr.db.new")
    if os.path.exists(tmp):
        os.remove(tmp)
    c = sqlite3.connect(tmp)
    c.executescript("""
    create table src (name text primary key, url text, ts text, bytes int);
    create table countries (id int primary key, name text, alpha3 text, description text, income_group text, link text);
    create table sectors (id int primary key, name text, description text);
    create table disb (fy int, country_id int, sector_id int, amount real);
    create table results (fy int, country_id int, sector_id int, result_id int, name text, rtype text, value real,
        male real, female real);
    create table files (name text primary key, path text, bytes int, src text);
    """)
    for y in range(2013, 2025):
        url = f"https://results.usaid.gov/results/data/{y}.json"
        b, ts = get(YEAR_TS, url)
        d = json.loads(b)
        c.execute("insert into src values (?,?,?,?)", (f"{y}.json", url, ts, len(b)))
        for x in d.get("countries", []):
            c.execute("insert or replace into countries values (?,?,?,?,?,?)", (x["id"], x["name"], x.get("alpha3_code"),
                      x.get("description"), x.get("income_group"), x.get("country_page_link")))
        for x in d.get("sectors", []):
            c.execute("insert or replace into sectors values (?,?,?)", (x["id"], x["name"], x.get("description")))
        for x in d.get("disbursements", []):
            c.execute("insert into disb values (?,?,?,?)", (x.get("fiscal_year") or y, x["country_id"], x["sector_id"], x.get("amount")))
        for x in d.get("results", []):
            r = x.get("result") or {}
            c.execute("insert into results values (?,?,?,?,?,?,?,?,?)", (x.get("fiscal_year") or y, x["country_id"], x["sector_id"],
                      x.get("result_id"), r.get("name"), r.get("result_type"), x.get("value"), x.get("male_value"), x.get("female_value")))
        print(y, len(d.get("disbursements", [])), "disbursements,", len(d.get("results", [])), "results", flush=True)
    b, ts = get(*FULL)
    open(os.path.join(DATA, "files", "usaid-dtr-fulldataset.zip"), "wb").write(b)
    c.execute("insert into src values (?,?,?,?)", ("usaid-dtr-fulldataset.zip", FULL[1], ts, len(b)))
    c.execute("insert into files values (?,?,?,?)", ("usaid-dtr-fulldataset.zip", "files/usaid-dtr-fulldataset.zip", len(b), "usaid-dtr-fulldataset.zip"))
    for i in zipfile.ZipFile(io.BytesIO(b)).infolist():
        p = os.path.join("files", i.filename)
        open(os.path.join(DATA, p), "wb").write(zipfile.ZipFile(io.BytesIO(b)).read(i))
        c.execute("insert into files values (?,?,?,?)", (i.filename, p, i.file_size, "usaid-dtr-fulldataset.zip"))
    c.execute("create index d1 on disb(country_id, fy)")
    c.execute("create index r1 on results(country_id, fy)")
    c.execute("create index r2 on results(sector_id, fy)")
    c.commit()
    c.close()
    os.replace(tmp, os.path.join(DATA, "dtr.db"))


if __name__ == "__main__":
    {"build": build}[sys.argv[1]]()
