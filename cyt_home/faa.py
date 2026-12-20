"""Looks up a broadcast drone serial number in a local copy of two public FAA lists (built by faa_update.py).

- Remote ID declarations: which make and model a serial number belongs to.
- Aircraft registry: owner of drones registered with an N-number. Ordinary drone registrations are not public.
"""
import os
import pathlib
import re
import sqlite3

DB = os.environ.get("FAA_DB", str(pathlib.Path(__file__).parent / "data" / "faa.sqlite"))


def clean(v):
    return re.sub(r"[^A-Z0-9]", "", str(v or "").upper())


def rid_format(s):
    """ANSI/CTA-2063-A: 4-character maker code, 1 character giving the length of the rest, then the maker's own number."""
    return bool(re.fullmatch(r"[0-9A-HJ-NP-Z]{4}[1-9A-F][0-9A-HJ-NP-Z]+", s)) and len(s) - 5 == int(s[4], 16)


def _open():
    db = sqlite3.connect(f"file:{DB}?mode=ro&immutable=1", uri=True)
    db.row_factory = sqlite3.Row
    return db


def _model(db, s):
    """(text, certain)"""
    found = [(r["make"], r["model"]) for r in db.execute("select distinct make, model from serials where serial=?", (s,))]
    found = found or [(r["make"], r["model"]) for r in db.execute("select distinct make, model from ranges where lo<=? and hi>=? and length(lo)=?", (s, s, len(s)))]
    sure = bool(found)
    if not found:
        rows = [r for r in db.execute("select distinct prefix, make, model from prefixes where substr(?,1,length(prefix))=prefix", (s,))]
        longest = max((len(r["prefix"]) for r in rows), default=0)
        found = [(r["make"], r["model"]) for r in rows if len(r["prefix"]) == longest]
    if found:
        makes = sorted({m for m, _ in found})
        models = sorted({m for _, m in found})
        return (" / ".join(makes[:2]) + " " + " or ".join(models[:2]) + (" or similar" if len(models) > 2 else "")).strip(), sure
    makes = [r["make"] for r in db.execute("select distinct make from makers where code=?", (s[:4],))] if rid_format(s) else []
    return (f"{makes[0]} (model not listed)", True) if len(makes) == 1 else ("", False)


def lookup(serial, registration=""):
    """{'model', 'model_sure', 'owners': [{n, name, place, government}]}; empty when nothing is known."""
    s, n = clean(serial), clean(registration)
    if len(s) < 6 and not n:
        return {}
    try:
        db = _open()
    except sqlite3.Error:
        return {}
    try:
        text, sure = _model(db, s) if len(s) >= 6 else ("", False)
        keys = [k for k in (s, s[5:] if rid_format(s) else "") if len(k) >= 10]  # the registry often has only the maker's own number
        owners = [r for k in keys for r in db.execute("select * from owners where serial=?", (k,))]
        if re.fullmatch(r"N[1-9][0-9A-Z]{0,4}", n):
            owners += db.execute("select * from owners where n=?", (n,)).fetchall()
        unique = {r["n"]: {"n": r["n"], "name": r["name"], "place": r["place"], "government": bool(r["government"])} for r in owners}
        return {"model": text, "model_sure": sure, "owners": list(unique.values())[:3]}
    except sqlite3.Error:
        return {}
    finally:
        db.close()


def status():
    try:
        db = _open()
        try:
            return {r["key"]: int(r["value"]) for r in db.execute("select key, value from meta")}
        finally:
            db.close()
    except (sqlite3.Error, ValueError):
        return {}


def enrich(reply):
    for d in reply.get("drones", []):
        d["faa"] = lookup(d.get("serial"), d.get("registration"))
    reply["faa"] = status()
    return reply
