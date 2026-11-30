"""Harvest the Environmental Compliance Database (ecd.usaid.gov) from the Wayback Machine.

    python3 tools/harvest.py cdx      # capture list -> src/cdx_all.txt (captures up to Apr 14, 2025)
    python3 tools/harvest.py browse   # newest saved copy of every "browse by bureau and year" page -> src/browse/
    python3 tools/harvest.py parse    # -> src/records.csv, src/files.csv, src/bureaus.csv

Last day before ecd.usaid.gov answered "service unavailable" (503) on Apr 15, 2025: captures after Apr 14 are ignored.
"""
import csv, gzip, html, io, os, re, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
SRC = os.path.join(ROOT, "src")
CDX = os.path.join(SRC, "cdx_all.txt")
UA = "WaybackMachineLabs-ECD-rebuild/1.0"
CUTOFF = "20250414"


def get(url, tries=6):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=120) as r:
                b = r.read()
                if r.headers.get("Content-Encoding") == "gzip" or b[:2] == b"\x1f\x8b":
                    b = gzip.decompress(b)
                return b
        except Exception as e:
            code = getattr(e, "code", None)
            if code == 404:
                return None
            time.sleep(min(120, 5 * 2 ** i))
    return None


def cdx():
    url = (f"https://web.archive.org/cdx/search/cdx?url=ecd.usaid.gov&matchType=domain"
           f"&fl=original,mimetype,statuscode,timestamp,length,digest&to={CUTOFF}&limit=500000")
    b = get(url)
    open(CDX, "wb").write(b)
    print(len(b.splitlines()), "captures")


def rows():
    for line in open(CDX, encoding="utf-8", errors="replace"):
        p = line.split()
        if len(p) >= 6:
            yield {"url": p[0], "mime": p[1], "status": p[2], "ts": p[3], "len": p[4], "digest": p[5]}


def browse_targets():
    """(b, y) -> newest 200 capture of browse.php?b=..&y=.. (no other parameters)."""
    best = {}
    for r in rows():
        if r["status"] != "200" or "browse.php?" not in r["url"]:
            continue
        q = r["url"].split("?", 1)[1]
        m = re.fullmatch(r"b=(\d+)&y=(\d{4})", q)
        if not m:
            continue
        k = (int(m.group(1)), int(m.group(2)))
        if k not in best or r["ts"] > best[k]["ts"]:
            best[k] = r
    return best


def browse():
    out = os.path.join(SRC, "browse")
    os.makedirs(out, exist_ok=True)
    t = browse_targets()
    print(len(t), "bureau/year pages")

    def one(item):
        (b, y), r = item
        f = os.path.join(out, f"b{b}_y{y}_{r['ts']}.html")
        if os.path.exists(f):
            return 0
        d = get(f"https://web.archive.org/web/{r['ts']}id_/{r['url']}")
        if d:
            open(f, "wb").write(d)
            return 1
        print("failed", b, y, r["ts"], flush=True)
        return 0

    with ThreadPoolExecutor(4) as ex:
        n = sum(ex.map(one, sorted(t.items())))
    print(n, "fetched")


def clean(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s))).strip()


ROW = re.compile(r"<tr>\s*<td[^>]*>\s*<a\s+title=\"([^\"]*)\"\s+href=\"javascript:\s*f_open_document\((\d+)\);\">.*?</a>\s*</td>"
                 r"\s*<td>(.*?)</td>\s*<td>(.*?)</td>\s*<td>(.*?)</td>\s*<td>(.*?)</td>", re.S)


def parse():
    out = os.path.join(SRC, "browse")
    recs, bureaus = {}, {}
    for fn in sorted(os.listdir(out)):
        m = re.match(r"b(\d+)_y(\d+)_(\d+)\.html", fn)
        if not m:
            continue
        b, y, ts = int(m.group(1)), int(m.group(2)), m.group(3)
        s = open(os.path.join(out, fn), encoding="utf-8", errors="replace").read()
        bm = re.search(r"Browse Mode\s*-\s*([^<]+)<", s)
        if bm:
            bureaus[b] = clean(bm.group(1))
        for x in ROW.finditer(s):
            did = int(x.group(2))
            rec = {"doc_id": did, "file_no": clean(x.group(1)), "title": clean(x.group(3)), "start": clean(x.group(4)),
                   "end": clean(x.group(5)), "approved": clean(x.group(6)), "bureau": b, "fy": y,
                   "src": f"https://web.archive.org/web/{ts}/https://ecd.usaid.gov/browse.php?b={b}&y={y}"}
            # A document can appear on more than one page; keep the newest copy's details.
            if did not in recs or ts > recs[did]["src"].split("/")[4]:
                recs[did] = rec
    with open(os.path.join(SRC, "records.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(next(iter(recs.values())).keys()))
        w.writeheader()
        for k in sorted(recs):
            w.writerow(recs[k])
    with open(os.path.join(SRC, "bureaus.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["bureau", "name"])
        for k in sorted(bureaus):
            w.writerow([k, bureaus[k]])
    # Files: newest real (200, not HTML) capture of each document file.
    files = {}
    for r in rows():
        if r["status"] != "200" or r["mime"].startswith("text/") or r["mime"] in ("warc/revisit",):
            continue
        u = r["url"].split("?")[0]
        path = re.sub(r"^https?://[^/]+", "", u)
        m = re.fullmatch(r"/repository/(pdf|doc)/(\d+)\.(pdf|docx?|xlsx?)", path, re.I)
        kind = None
        if m:
            kind, key = "doc", m.group(2)
        elif path.startswith("/faa/source/"):
            kind, key = "faa", path.rsplit("/", 1)[1]
        elif path.startswith(("/repository/titlexiii/", "/repository/mdb/", "/frameworks/source/")):
            kind, key = path.split("/")[2] if path.startswith("/repository") else "frameworks", path.rsplit("/", 1)[1]
        if not kind:
            continue
        try:
            ln = int(r["len"])
        except ValueError:
            ln = 0
        k = (kind, key, path.rsplit(".", 1)[-1].lower())
        if k not in files or r["ts"] > files[k]["ts"]:
            files[k] = {"kind": kind, "key": key, "ext": k[2], "url": u, "ts": r["ts"], "len": ln, "mime": r["mime"]}
    with open(os.path.join(SRC, "files.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["kind", "key", "ext", "url", "ts", "len", "mime"])
        w.writeheader()
        for k in sorted(files):
            w.writerow(files[k])
    by = {}
    for v in files.values():
        by[v["kind"]] = by.get(v["kind"], 0) + 1
    ids = {int(v["key"]) for v in files.values() if v["kind"] == "doc"}
    print(len(recs), "catalogue records;", len(bureaus), "bureaus; files", by,
          "; records with a file", sum(1 for d in recs if d in ids), "; files with no record", len(ids - set(recs)))


if __name__ == "__main__":
    {"cdx": cdx, "browse": browse, "parse": parse}[sys.argv[1]]()
