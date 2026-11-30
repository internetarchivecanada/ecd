"""Build ecd.db from src/ (made by harvest.py).

Tables
  records  one row per environmental review document listed on a saved "browse" page (plus files never listed there)
  extras   the side collections: FAA 118/119 analyses, country frameworks, MDB Team reports, field review reports
  bureaus  bureau number -> name, with counts
  fts      full-text index of record titles and file numbers
  meta     counts for the site
"""
import csv, json, os, re, sqlite3

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SRC = os.path.join(ROOT, "src")
OUT = os.environ.get("ECD_DB", os.path.join(ROOT, "ecd.db"))
WB = "https://web.archive.org/web/"
MONTH = {"J": "June", "D": "December", "M": "March", "A": "April", "N": "November", "O": "October", "S": "September",
         "F": "February"}


def main():
    if os.path.exists(OUT):
        os.remove(OUT)
    c = sqlite3.connect(OUT)
    c.executescript("""
    create table records (doc_id int primary key, file_no text, title text, act_start text, act_end text, approved text,
        fy int, bureau int, src text, listed int, file_ext text, file_url text, file_ts text, file_len int);
    create table extras (fid text primary key, kind text, key text, title text, place text, year int, sort text,
        file_url text, file_ts text, file_len int);
    create table bureaus (bureau int primary key, name text, n int, nfile int);
    create table meta (k text primary key, v text);
    """)
    files = list(csv.DictReader(open(os.path.join(SRC, "files.csv"))))
    docfile = {}
    for f in files:
        if f["kind"] == "doc":
            k = int(f["key"])
            # Prefer the PDF when a document was saved in more than one format.
            if k not in docfile or (f["ext"] == "pdf" and docfile[k]["ext"] != "pdf"):
                docfile[k] = f
    recs = list(csv.DictReader(open(os.path.join(SRC, "records.csv"))))
    seen = set()
    for r in recs:
        d = int(r["doc_id"])
        seen.add(d)
        f = docfile.get(d)
        c.execute("insert into records values (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (d, r["file_no"], r["title"], r["start"], r["end"], r["approved"], int(r["fy"]), int(r["bureau"]),
                   r["src"], 1, f and f["ext"], f and f["url"], f and f["ts"], f and int(f["len"] or 0)))
    unlisted = 0
    for d, f in docfile.items():
        if d not in seen and d > 0:
            unlisted += 1
            c.execute("insert into records (doc_id, listed, file_ext, file_url, file_ts, file_len) values (?,?,?,?,?,?)",
                      (d, 0, f["ext"], f["url"], f["ts"], int(f["len"] or 0)))
    for f in files:
        if f["kind"] == "doc":
            continue
        stem = f["key"].rsplit(".", 1)[0]
        place, year, title, sort = None, None, stem.replace("_", " "), stem
        if f["kind"] == "faa":
            m = re.match(r"(.+?)[_ -](\d{4})", stem)
            if m:
                place, year = m.group(1).replace("_", " "), int(m.group(2))
            title = f"FAA 118/119 analysis: {place or stem.replace('_', ' ')}{f' ({year})' if year else ''}"
        elif f["kind"] == "frameworks":
            place = stem.replace("_", " ")
            title = f"Regulatory framework: {place}"
        elif f["kind"] == "mdb":
            m = re.fullmatch(r"(\d{4})([A-Z])", stem)
            if m:
                year = int(m.group(1))
                title = f"MDB Team summary report to Congress, {MONTH.get(m.group(2), m.group(2))} {year}"
            else:
                title = "MDB Team: " + stem.replace("_", " ")
        elif f["kind"] == "titlexiii":
            m = re.search(r"(\d+)$", stem)
            sort = f"{int(m.group(1)):05d}" if m else stem
            title = f"Pre- or post-approval field review report {m.group(1) if m else stem}"
        c.execute("insert into extras values (?,?,?,?,?,?,?,?,?,?)",
                  (f"{f['kind']}:{f['key']}", f["kind"], f["key"], title, place, year, sort, f["url"], f["ts"],
                   int(f["len"] or 0)))
    for b, name in csv.reader(open(os.path.join(SRC, "bureaus.csv"))):
        if b == "bureau":
            continue
        n, nf = c.execute("select count(*), count(file_url) from records where bureau=?", (int(b),)).fetchone()
        c.execute("insert into bureaus values (?,?,?,?)", (int(b), name.replace("Resillience", "Resilience"), n, nf))
    c.execute("create virtual table fts using fts5(title, file_no, content='records', content_rowid='doc_id', "
              "tokenize='unicode61 remove_diacritics 2')")
    c.execute("insert into fts(rowid, title, file_no) select doc_id, coalesce(title,''), coalesce(file_no,'') from records")
    c.execute("create index r_b on records(bureau, fy)")
    c.execute("create index r_fy on records(fy)")
    q = lambda s: c.execute(s).fetchone()[0]
    meta = {
        "records": q("select count(*) from records where listed=1"),
        "with_file": q("select count(*) from records where listed=1 and file_url is not null"),
        "unlisted": unlisted,
        "files": q("select count(*) from records where file_url is not null") + q("select count(*) from extras"),
        "bytes": q("select coalesce(sum(file_len),0) from records") + q("select coalesce(sum(file_len),0) from extras"),
        "fy_min": q("select min(fy) from records where fy > 1900"),
        "fy_max": q("select max(fy) from records"),
        "bureaus": q("select count(*) from bureaus"),
        "browse_pages": len(os.listdir(os.path.join(SRC, "browse"))),
        "extras": {k: n for k, n in c.execute("select kind, count(*) from extras group by 1")},
        "newest_browse": max(re.search(r"_(\d{14})\.html", f).group(1) for f in os.listdir(os.path.join(SRC, "browse"))),
    }
    for k, v in meta.items():
        c.execute("insert into meta values (?,?)", (k, json.dumps(v)))
    c.commit()
    c.execute("vacuum")
    print(json.dumps(meta, indent=1))


if __name__ == "__main__":
    main()
