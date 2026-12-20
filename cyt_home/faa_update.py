"""Rebuild data/faa.sqlite from two public FAA lists. Run it weekly. The old copy stays if anything looks wrong.

Makers and models come from the website behind uasdoc.faa.gov, which has no documented API and may change.
"""
import collections
import csv
import io
import json
import os
import pathlib
import re
import sqlite3
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from faa import DB, clean, rid_format

API = "https://uasdoc.faa.gov/api/v1/"
REGISTRY = "https://registry.faa.gov/database/ReleasableAircraft.zip"
AGENT = {"User-Agent": "Mozilla/5.0", "client": "external", "Accept": "application/json"}
PAGE = 200


def get(path, **query):
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(API + path + "?" + urllib.parse.urlencode(query), headers=AGENT), timeout=90) as r:
                return json.load(r)["data"]
        except (OSError, ValueError, KeyError):
            if attempt == 3:
                raise
            time.sleep(5 * (attempt + 1))


def declarations():
    docs, page = [], 0
    while True:
        d = get("publicDOCRev", itemsPerPage=100, pageIndex=page)
        docs += d["items"]
        page += 1
        if not d["items"] or len(docs) >= d["totalItems"]:
            return [i for i in docs if i["docType"] == "rid" and i["status"] == "accepted"]


def serials(doc):
    """Some makers list 100,000 serials one by one. For those, sample pages across the list and keep the shared beginnings."""
    ask = lambda page: get("serialNumbers", findBy="docTrackingNumber", docTrackingNumber=doc["trackingNumber"], itemsPerPage=PAGE, pageIndex=page)
    first = ask(0)
    total, items = first["totalItems"], first["items"]
    last = (total - 1) // PAGE if total else 0
    for page in range(1, last + 1) if last <= 5 else sorted({round(last * k / 5) for k in range(1, 6)}):
        items += ask(page)["items"]
    return doc, total, items


def digest(doc, total, items):
    ranges, exact = set(), set()
    for i in items:
        value = str(i.get("value") or "").upper()
        if i.get("type") == "RANGE":
            ends = [clean(v) for v in value.split("-")]
            if len(ends) == 2 and len(ends[0]) == len(ends[1]) >= 6 and ends[0] <= ends[1]:
                ranges.add(tuple(ends))
        elif len(clean(value)) >= 6:
            exact.add(clean(value))
    prefixes = set()
    if total > len(items):
        groups = collections.defaultdict(list)
        for s in exact:
            groups[s[:8]].append(s)
        prefixes = {os.path.commonprefix(g) for g in groups.values() if len(g) > 1 and len(g[0]) >= 10}
        prefixes = {p if len(p) < 12 else p[:12] for p in prefixes}
    return ranges, exact, prefixes


def registry(path, makers):
    """Drone rows only; people who own ordinary aircraft are not copied."""
    with zipfile.ZipFile(path) as z:
        def rows(name):
            r = csv.reader(io.TextIOWrapper(z.open(name), "utf-8-sig", errors="replace"))
            head = [x.strip() for x in next(r)]
            for x in r:
                yield dict(zip(head, (v.strip() for v in x)))
        ref = {r["CODE"]: r for r in rows("ACFTREF.txt")}
        for m in rows("MASTER.txt"):
            kind, s = ref.get(m["MFR MDL CODE"], {}), clean(m["SERIAL NUMBER"])
            first = clean((kind.get("MFR", "").split() or [""])[0])
            drone = kind.get("AC-WEIGHT") == "CLASS 4" or first in makers or (rid_format(s) and not kind.get("TC-DATA-SHEET"))
            if drone and len(s) >= 10 and m["NAME"]:
                yield "N" + m["N-NUMBER"], s, m["NAME"], ", ".join(x for x in (m["CITY"].title(), m["STATE"]) if x), int(m["TYPE REGISTRANT"] == "5")


def main():
    docs = declarations()
    with ThreadPoolExecutor(3) as pool:  # be gentle with the FAA's site
        lists = list(pool.map(serials, docs))
    out = pathlib.Path(DB)
    out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        zip_path, new = os.path.join(tmp, "registry.zip"), os.path.join(tmp, "faa.sqlite")
        with urllib.request.urlopen(urllib.request.Request(REGISTRY, headers={"User-Agent": "Mozilla/5.0"}), timeout=300) as r, open(zip_path, "wb") as f:
            while chunk := r.read(1 << 20):
                f.write(chunk)
        db = sqlite3.connect(new)
        db.executescript("""create table serials(serial, make, model); create table ranges(lo, hi, make, model); create table prefixes(prefix, make, model);
            create table makers(code, make); create table owners(n, serial, name, place, government); create table meta(key primary key, value);""")
        for doc, total, items in lists:
            make, model = " ".join(doc["makeName"].split())[:60], " ".join((doc["modelName"] or "").split())[:60]
            ranges, exact, prefixes = digest(doc, total, items)
            db.executemany("insert into ranges values(?,?,?,?)", [(*r, make, model) for r in ranges])
            db.executemany("insert into serials values(?,?,?)", [(s, make, model) for s in exact])
            db.executemany("insert into prefixes values(?,?,?)", [(p, make, model) for p in prefixes])
            db.executemany("insert into makers values(?,?)", {(s[:4], make) for s in exact | {r[0] for r in ranges} if rid_format(s)})
        words = {clean(d["makeName"].split()[0]) for d, _, _ in lists if d["makeName"].split()} - {"THE", "AIR", "AERO", "AVIATION", "AMERICAN"}
        db.executemany("insert into owners values(?,?,?,?,?)", registry(zip_path, {w for w in words if len(w) >= 3}))
        db.executescript("create index i1 on serials(serial); create index i2 on owners(serial); create index i3 on owners(n); create index i4 on makers(code);")
        count = lambda q: db.execute(q).fetchone()[0]
        meta = {"updated": int(time.time()), "models": len(lists), "registered": count("select count(*) from owners"), "government": count("select count(*) from owners where government=1")}
        db.executemany("insert into meta values(?,?)", meta.items())
        db.commit()
        db.close()
        if meta["models"] < 300 or meta["registered"] < 5000:
            sys.exit(f"The FAA lists look incomplete, so the old copy stays: {meta}")
        os.chmod(new, 0o600)
        os.replace(new, out)
    print(time.strftime("%F %T"), meta)


if __name__ == "__main__":
    main()
