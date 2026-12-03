"""Copy every saved ECD file from the Wayback Machine, then read it: page count, text, first-page thumbnail, and OCR
(Tesseract, English, 200 dpi, up to 200 pages) for scanned PDFs with under 100 characters of text a page.
Resumable: files already copied or read are skipped.

    python3 tools/files.py run      # copy + read everything (about 3,000 files, 4 GB)
    python3 tools/files.py status

Output in $ECD_DATA (default /Volumes/8tb-ext/data/ecd):
  files/<kind>/<key>.<ext>
  thumbs/<fid with ':' -> '_'>.jpg
  text.db: doc(fid, pages, chars, thumb, ocr, err, done) + FTS5 body(fid, text)
fid is 'doc:<doc_id>' for review documents and '<kind>:<file name>' for the side collections.
"""
import glob, os, re, shutil, sqlite3, subprocess, sys, tempfile, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
DB = os.environ.get("ECD_DB", os.path.join(ROOT, "ecd.db"))
DATA = os.environ.get("ECD_DATA", "/Volumes/8tb-ext/data/ecd")
TEXTDB = os.path.join(DATA, "text.db")
BIN = "/opt/homebrew/bin"
UA = "WaybackMachineLabs-ECD-rebuild/1.0"
MAXCHARS, THIN, OCR_PAGES = 400_000, 100, 200
os.environ["OMP_THREAD_LIMIT"] = "1"


def log(*a):
    print(time.strftime("%F %T"), *a, flush=True)


def items():
    c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    out = [(f"doc:{d}", "doc", f"{d}.{e}", u, t) for d, e, u, t in
           c.execute("select doc_id, file_ext, file_url, file_ts from records where file_url is not null")]
    out += [(fid, k, key, u, t) for fid, k, key, u, t in c.execute("select fid, kind, key, file_url, file_ts from extras")]
    return out


def path(kind, name):
    return os.path.join(DATA, "files", kind, name)


def fetch(it):
    fid, kind, name, url, ts = it
    p = path(kind, name)
    if os.path.exists(p) and os.path.getsize(p) > 0:
        return fid, "have"
    os.makedirs(os.path.dirname(p), exist_ok=True)
    src = f"https://web.archive.org/web/{ts}id_/{url}"
    for i in range(6):
        try:
            req = urllib.request.Request(src, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=300) as r:
                b = r.read()
                ct = r.headers.get("Content-Type", "")
            if ct.startswith("text/html") or b[:15].lower().lstrip().startswith((b"<!doctype", b"<html")):
                return fid, "html, not a file"
            with open(p + ".part", "wb") as f:
                f.write(b)
            os.replace(p + ".part", p)
            return fid, "ok"
        except Exception as e:
            if getattr(e, "code", None) in (403, 404, 410):
                return fid, f"HTTP {e.code}"
            time.sleep(min(120, 5 * 2 ** i))
    return fid, "failed after retries"


def run_cmd(args, timeout):
    return subprocess.run(args, capture_output=True, timeout=timeout)


def ocr_pdf(f, pages):
    tmp = tempfile.mkdtemp(prefix="ecd-ocr-", dir=os.path.join(DATA, "tmp"))
    parts = []
    try:
        for p in range(1, min(pages, OCR_PAGES) + 1):
            try:
                run_cmd([f"{BIN}/pdftoppm", "-r", "200", "-gray", "-f", str(p), "-l", str(p), "-singlefile", f, tmp + "/p"], 180)
                if os.path.exists(tmp + "/p.pgm"):
                    t = run_cmd([f"{BIN}/tesseract", tmp + "/p.pgm", "-", "-l", "eng", "--psm", "1"], 300)
                    parts.append(t.stdout.decode("utf-8", "replace"))
                    os.remove(tmp + "/p.pgm")
            except subprocess.TimeoutExpired:
                pass
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return "\n".join(parts)


def tidy(t):
    t = re.sub(r"[ \t\f\v]+", " ", t)
    return re.sub(r"\n\s*\n+", "\n", t).strip()[:MAXCHARS]


def read(it):
    fid, kind, name, url, ts = it
    f = path(kind, name)
    out = {"fid": fid, "pages": None, "text": "", "thumb": 0, "ocr": 0, "err": None}
    try:
        ext = name.rsplit(".", 1)[-1].lower()
        if ext == "pdf":
            m = re.search(rb"Pages:\s+(\d+)", run_cmd([f"{BIN}/pdfinfo", f], 60).stdout)
            out["pages"] = int(m.group(1)) if m else None
            out["text"] = tidy(run_cmd([f"{BIN}/pdftotext", "-enc", "UTF-8", "-q", f, "-"], 300).stdout.decode("utf-8", "replace"))
            tp = os.path.join(DATA, "thumbs", fid.replace(":", "_"))
            os.makedirs(os.path.dirname(tp), exist_ok=True)
            run_cmd([f"{BIN}/pdftoppm", "-f", "1", "-l", "1", "-singlefile", "-scale-to-y", "320", "-scale-to-x", "-1",
                     "-jpeg", "-jpegopt", "quality=80", f, tp], 120)
            out["thumb"] = int(os.path.exists(tp + ".jpg"))
            if out["pages"] and len(out["text"]) < THIN * out["pages"]:
                t = tidy(ocr_pdf(f, out["pages"]))
                if len(t) > len(out["text"]):
                    out["text"], out["ocr"] = t, 1
            if not out["pages"] and not out["text"]:
                out["err"] = "unreadable PDF"
        elif ext in ("doc", "docx"):
            out["text"] = tidy(run_cmd(["/usr/bin/textutil", "-convert", "txt", "-stdout", f], 120).stdout.decode("utf-8", "replace"))
            if not out["text"]:
                out["err"] = "unreadable Word file"
        else:
            out["err"] = f"not read ({ext})"
    except subprocess.TimeoutExpired as e:
        out["err"] = f"timeout: {e.cmd[0].split('/')[-1]}"
    except Exception as e:
        out["err"] = f"{type(e).__name__}: {e}"[:200]
    return out


def tconn():
    c = sqlite3.connect(TEXTDB, timeout=300)
    c.execute("pragma journal_mode=wal")
    c.execute("create table if not exists doc (fid text primary key, pages int, chars int, thumb int, ocr int, err text, done real)")
    c.execute("create table if not exists fetch (fid text primary key, result text, done real)")
    c.execute("create virtual table if not exists body using fts5(fid unindexed, text, tokenize='unicode61 remove_diacritics 2')")
    return c


def settle(path, wait=20):
    """Leave a database as an ordinary file once this job has finished with it.

    The site opens these files read-only, as another user. A file left in write-ahead-log mode cannot be opened that
    way after the job has gone, because the -shm file it needs goes with the job, and the site then finds nothing.
    If another program still has the file open, the mode stays as it is and so do its -wal and -shm files, which
    works too."""
    if not os.path.exists(path):
        return
    try:
        c = sqlite3.connect(path, timeout=wait)
        mode = c.execute("pragma journal_mode=delete").fetchone()[0]
        c.close()
    except sqlite3.Error as e:
        mode = "unchanged (%s)" % e
    print(time.strftime("%F %T"), os.path.basename(path), "journal mode:", mode, flush=True)


def run():
    os.makedirs(os.path.join(DATA, "tmp"), exist_ok=True)
    for d in glob.glob(os.path.join(DATA, "tmp", "ecd-ocr-*")):
        shutil.rmtree(d, ignore_errors=True)
    c = tconn()
    its = items()
    done = {r[0] for r in c.execute("select fid from fetch where result in ('ok','have')")}
    todo = [i for i in its if i[0] not in done]
    log(len(its), "files;", len(todo), "to copy")
    with ThreadPoolExecutor(8) as ex:
        for n, (fid, res) in enumerate(ex.map(fetch, todo), 1):
            c.execute("insert or replace into fetch values (?,?,?)", (fid, res, time.time()))
            if n % 100 == 0:
                c.commit()
                log("copied", n)
    c.commit()
    ok = {r[0] for r in c.execute("select fid from fetch where result in ('ok','have')")}
    read_done = {r[0] for r in c.execute("select fid from doc")}
    todo = [i for i in its if i[0] in ok and i[0] not in read_done]
    log(len(todo), "to read")
    with ThreadPoolExecutor(6) as ex:
        for n, o in enumerate(ex.map(read, todo), 1):
            c.execute("insert or replace into doc values (?,?,?,?,?,?,?)",
                      (o["fid"], o["pages"], len(o["text"]), o["thumb"], o["ocr"], o["err"], time.time()))
            if o["text"]:
                c.execute("insert into body(fid, text) values (?,?)", (o["fid"], o["text"]))
            c.commit()
            if n % 100 == 0:
                log("read", n)
    c.close()
    status()
    settle(TEXTDB)


def status():
    c = tconn()
    print("copy:", dict(c.execute("select result, count(*) from fetch group by 1").fetchall()))
    print("read: files %s, with text %s, OCR %s, thumbs %s, errors %s" %
          c.execute("select count(*), sum(chars>0), sum(ocr), sum(thumb), sum(err is not null) from doc").fetchone())
    c.close()


if __name__ == "__main__":
    {"run": run, "status": status}[sys.argv[1]]()
