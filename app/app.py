"""Environmental Compliance Database, rebuilt from Wayback Machine captures of ecd.usaid.gov.
Flask + SQLite (FTS5). Served under a path prefix (X-Forwarded-Prefix)."""
import json, os, re, sqlite3, threading
from markupsafe import Markup, escape
from flask import Flask, render_template, request, abort, redirect, url_for, send_file, jsonify
import rebuilt_strip  # the shared "USAID, Rebuilt" bar; owned by the usaid-rebuilt repo, do not edit the copy here

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
DB = os.environ.get("ECD_DB", os.path.join(ROOT, "ecd.db"))
DATA = os.environ.get("ECD_DATA", "/Volumes/8tb-ext/data/ecd")
TEXTDB = os.path.join(DATA, "text.db")
PER = 50
app = Flask(__name__)
app.jinja_env.globals.update(rebuilt_css=Markup(rebuilt_strip.css_tag()), rebuilt_strip=Markup(rebuilt_strip.html("ecd")))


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
        c = _local.c = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, check_same_thread=False)
        c.row_factory = sqlite3.Row
    return c


def tdb():
    c = getattr(_local, "t", None)
    if c is None and os.path.exists(TEXTDB):
        c = _local.t = sqlite3.connect(f"file:{TEXTDB}?mode=ro", uri=True, check_same_thread=False, timeout=10)
        c.row_factory = sqlite3.Row
    return c


def textinfo(fids):
    c = tdb()
    if not c or not fids:
        return {}
    try:
        q = ",".join("?" * len(fids))
        return {r["fid"]: r for r in c.execute(f"select fid, pages, chars, thumb, ocr from doc where fid in ({q})", list(fids))}
    except sqlite3.Error:
        return {}


def text_counts():
    c = tdb()
    if not c:
        return {"read": 0, "text": 0, "ocr": 0}
    try:
        r = c.execute("select count(*), coalesce(sum(chars>0),0), coalesce(sum(ocr),0) from doc").fetchone()
        return {"read": r[0], "text": r[1], "ocr": r[2]}
    except sqlite3.Error:
        return {"read": 0, "text": 0, "ocr": 0}


_meta, _bureaus = None, None


def meta():
    global _meta
    if _meta is None:
        _meta = {r["k"]: json.loads(r["v"]) for r in db().execute("select * from meta")}
    return _meta


def bureaus():
    global _bureaus
    if _bureaus is None:
        _bureaus = {r["bureau"]: r for r in db().execute("select * from bureaus order by name")}
    return _bureaus


MO = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


@app.template_filter("d")
def fmt_ts(ts):
    if not ts or len(ts) < 8:
        return ""
    return f"{MO[int(ts[4:6])]} {int(ts[6:8])}, {ts[:4]}"


@app.template_filter("iso")
def fmt_iso(s):
    m = re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)", s or "")
    if not m or m.group(2) == "00":
        return s or ""
    return f"{MO[int(m.group(2))]} {int(m.group(3))}, {m.group(1)}"


@app.template_filter("n")
def fmt_n(x):
    return f"{x:,}" if isinstance(x, int) else x


@app.template_filter("mb")
def fmt_mb(b):
    if not b:
        return ""
    return f"{b / 1e6:.1f} MB" if b >= 1e5 else f"{max(1, round(b / 1e3))} KB"


def wb(ts, url, raw=False):
    return f"https://web.archive.org/web/{ts}{'id_' if raw else ''}/{url}"


WBH = "https://web.archive.org/web/"
ORIG = {
    "banner": ("The ECD's own banner (the USAID logo at its left is left out)", WBH + "20250117224922/https://ecd.usaid.gov/images/ecd_banner.png"),
    "home": ("The ECD homepage, January 17, 2025", WBH + "20250117222101/https://ecd.usaid.gov/"),
    "faa": ("FAA 118/119 analyses page", WBH + "20240914153454/https://ecd.usaid.gov/faa/index.php"),
    "frameworks": ("Environmental frameworks page", WBH + "20240726024126/https://ecd.usaid.gov/frameworks/index.php"),
    "mdb": ("Multilateral Development Bank Team page", WBH + "20241220003449/https://ecd.usaid.gov/mdb.php"),
}
KINDS = {
    "faa": ("FAA 118/119 analyses", "Biodiversity (Foreign Assistance Act section 119) and tropical forestry (section 118) analyses: "
            "the country-level studies USAID had to prepare for each country strategy."),
    "frameworks": ("Country regulatory frameworks", "Summaries of partner countries' environmental, occupational health and safety, "
                   "and gender equality laws, written to help USAID staff and partners comply with them."),
    "mdb": ("MDB Team summary reports to Congress", "Reports by USAID's Multilateral Development Bank (MDB) Team to the U.S. Congress "
            "on the environmental effects of projects proposed by the World Bank and other development banks."),
    "titlexiii": ("Field review reports", "The MDB Team's pre- and post-approval field review reports on development bank projects."),
}
app.jinja_env.globals.update(wb=wb, meta=meta, bureaus=bureaus, text_counts=text_counts, ORIG=ORIG, KINDS=KINDS)


def fts_query(q):
    terms = []
    for w in re.findall(r"[\w'-]+", q, re.U)[:12]:
        w = w.replace('"', "")
        terms.append(f'"{w}"*' if len(w) >= 3 else f'"{w}"')
    return " ".join(terms)


FILTERS = {"": "", "file": "and r.file_url is not null", "nofile": "and r.file_url is null"}


def snip(s):
    t = re.sub(r"[.·_\-–—=*]{4,}", " … ", s)
    t = re.sub(r"\s+", " ", t)
    return Markup(str(escape(t)).replace("\x01", "<mark>").replace("\x02", "</mark>"))


@app.route("/")
def home():
    yrs = db().execute("select fy, count(*) n from records where listed=1 group by fy order by fy desc").fetchall()
    return render_template("home.html", yrs=yrs)


@app.route("/search")
def search():
    q = (request.args.get("q") or "").strip()
    have = request.args.get("have", "")
    have = have if have in FILTERS else ""
    inside = request.args.get("in") == "text"
    page = max(1, min(200, int(request.args.get("page", 1) or 1)))
    rows, total, snips, extras, failed = [], 0, {}, {}, False
    if q and inside:
        fq = fts_query(q)
        try:
            if not tdb():
                raise sqlite3.OperationalError("no text yet")
            hits = tdb().execute("select fid, snippet(body, 1, char(1), char(2), ' … ', 18) s from body where body match ? "
                                 "order by rank limit ? offset ?", (fq, PER, (page - 1) * PER)).fetchall()
            total = tdb().execute("select count(*) from body where body match ?", (fq,)).fetchone()[0]
        except sqlite3.OperationalError:
            # The text index could not be read. Say so: "0 files" would claim there is nothing to find.
            hits, failed = [], True
        docs = [int(h["fid"][4:]) for h in hits if h["fid"].startswith("doc:")]
        byd = {r["doc_id"]: r for r in db().execute(f"select * from records where doc_id in ({','.join('?' * len(docs))})", docs)} if docs else {}
        xs = [h["fid"] for h in hits if not h["fid"].startswith("doc:")]
        extras = {r["fid"]: r for r in db().execute(f"select * from extras where fid in ({','.join('?' * len(xs))})", xs)} if xs else {}
        for h in hits:
            snips[h["fid"]] = snip(h["s"])
            if h["fid"].startswith("doc:"):
                r = byd.get(int(h["fid"][4:]))
                if r:
                    rows.append(("doc", r))
            elif h["fid"] in extras:
                rows.append(("x", extras[h["fid"]]))
    elif q:
        n = re.sub(r"\D", "", q)
        if q.isdigit() and db().execute("select 1 from records where doc_id=?", (int(n),)).fetchone() and page == 1:
            return redirect(url_for("record", doc_id=int(n)))
        fq = fts_query(q)
        if fq:
            try:
                total = db().execute(f"select count(*) from fts join records r on r.doc_id=fts.rowid where fts match ? {FILTERS[have]}",
                                     (fq,)).fetchone()[0]
                rows = [("doc", r) for r in db().execute(
                    f"select r.* from fts join records r on r.doc_id=fts.rowid where fts match ? {FILTERS[have]} "
                    f"order by bm25(fts, 5.0, 3.0), r.approved desc limit ? offset ?", (fq, PER, (page - 1) * PER))]
            except sqlite3.OperationalError:
                rows, total, failed = [], 0, True
    fids = [("doc:%d" % r["doc_id"]) if k == "doc" else r["fid"] for k, r in rows]
    return render_template("search.html", q=q, have=have, inside=inside, rows=rows, total=total, page=page, per=PER,
                           snips=snips, failed=failed, ti=textinfo(fids)), (503 if failed else 200)


@app.route("/bureau/<int:b>")
def bureau(b):
    if b not in bureaus():
        abort(404)
    yrs = db().execute("select fy, count(*) n, count(file_url) f from records where bureau=? group by fy order by fy desc", (b,)).fetchall()
    y = request.args.get("y", type=int) or (yrs[0]["fy"] if yrs else None)
    rows = db().execute("select * from records where bureau=? and fy=? order by approved desc, doc_id desc", (b, y)).fetchall()
    return render_template("bureau.html", b=bureaus()[b], yrs=yrs, y=y, rows=rows,
                           ti=textinfo(["doc:%d" % r["doc_id"] for r in rows]))


@app.route("/year/<int:y>")
def year(y):
    rows = db().execute("select * from records where fy=? and listed=1 order by approved desc, doc_id desc", (y,)).fetchall()
    if not rows:
        abort(404)
    return render_template("year.html", y=y, rows=rows, ti=textinfo(["doc:%d" % r["doc_id"] for r in rows]))


@app.route("/document/<int:doc_id>")
def record(doc_id):
    r = db().execute("select * from records where doc_id=?", (doc_id,)).fetchone()
    if not r:
        abort(404)
    return render_template("record.html", r=r, t=textinfo(["doc:%d" % doc_id]).get("doc:%d" % doc_id))


@app.route("/collection/<kind>")
def collection(kind):
    if kind not in KINDS:
        abort(404)
    order = "place, year desc" if kind in ("faa", "frameworks") else ("year desc, sort desc" if kind == "mdb" else "sort")
    rows = db().execute(f"select * from extras where kind=? order by {order}", (kind,)).fetchall()
    return render_template("collection.html", kind=kind, rows=rows, ti=textinfo([r["fid"] for r in rows]))


@app.route("/unlisted")
def unlisted():
    rows = db().execute("select * from records where listed=0 order by doc_id desc").fetchall()
    return render_template("unlisted.html", rows=rows, ti=textinfo(["doc:%d" % r["doc_id"] for r in rows]))


@app.route("/thumb/<fid>.jpg")
def thumb(fid):
    if not re.fullmatch(r"[a-z]+_[\w.\-]+", fid):
        abort(404)
    p = os.path.join(DATA, "thumbs", fid + ".jpg")
    if not os.path.exists(p):
        abort(404)
    return send_file(p, mimetype="image/jpeg", max_age=86400 * 30)


@app.route("/about")
def about():
    return render_template("about.html")


# ------------------------------------------------------------------ search across all USAID rebuilds
def found(q, total, results, more, capped=False):
    """What the search across all rebuilds (/usaid-rebuilt/search/) asks each one for: how many matches (capped: the
    count stopped there, the real number is higher) and the first few."""
    r = jsonify(q=q, total=total, capped=capped, more=more, results=results)
    r.headers["Cache-Control"] = "public, max-age=600"
    r.headers["X-Robots-Tag"] = "noindex"
    return r


@app.route("/search.json")
def search_json():
    q = (request.args.get("q") or "").strip()[:200]
    fq = fts_query(q)
    rows, total = [], 0
    if fq:
        try:
            total = db().execute("select count(*) from fts where fts match ?", (fq,)).fetchone()[0]
            rows = db().execute("select r.* from fts join records r on r.doc_id=fts.rowid where fts match ? "
                                "order by bm25(fts, 5.0, 3.0), r.approved desc limit 5", (fq,)).fetchall()
        except sqlite3.OperationalError:
            return jsonify(error="search could not be run"), 503
    res = [dict(title=r["title"] or r["file_no"] or "(no title recorded)", url=url_for("record", doc_id=r["doc_id"]),
                note=" · ".join(x for x in ("Approved " + fmt_iso(r["approved"]) if r["approved"] else "",
                                            "File saved" if r["file_url"] else "No saved file") if x))
           for r in rows]
    return found(q, total, res, url_for("search", q=q))


@app.errorhandler(404)
def nf(e):
    return render_template("404.html"), 404
