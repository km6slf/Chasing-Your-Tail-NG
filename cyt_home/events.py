"""Events for other programs: which drone flights are news, and a numbered feed that programs and AI agents can follow."""
import json
import sqlite3
import threading
import time

WAIT, FRESH, NEW_FLIGHT = 20, 120, 30 * 60  # seconds
KEEP = 10000
MAX_WAITING = 20          # long requests at the same time
BURST, BURST_WINDOW = 30, 10 * 60  # drone events; a flood of fake drones must not push out everything else


def new_flights(flights, drones, now):
    """Yield (kind, drone, saved flight, drone position, operator position) for what is news, and keep `flights` up to date.

    kind is "detected" (once per flight, after waiting a moment for positions) or "operator" (the operator appeared later).
    A flight is marked as reported only when the caller comes back for more, so a failed report is tried again.
    """
    for d in drones:
        f = None
        for key, known in flights.items():  # also when a drone's ID arrives after its radio address
            if key == d["id"] or set(known["macs"]) & set(d["macs"]):
                f = known
                if key != d["id"]:
                    flights[d["id"]] = flights.pop(key)
                break
        if f is None or d["last_seen"] - f["last_seen"] > NEW_FLIGHT:
            if now - d["last_seen"] > FRESH:
                continue
            f = flights[d["id"]] = {"start": now, "sent": False, "operator": False}
        f.update(last_seen=d["last_seen"], macs=d["macs"])
        since = f["start"] - 60  # ignore positions left over from an earlier flight
        position = next((p for p in reversed(d.get("track") or []) if p[0] >= since), None)
        operator = d.get("operator") if d.get("operator_seen", 0) >= since else None
        if not f["sent"]:
            if (position and operator and d.get("serial")) or now - f["start"] >= WAIT:
                yield "detected", d, f, position, operator
                f.update(sent=True, operator=bool(operator))
        elif operator and not f["operator"]:
            yield "operator", d, f, position, operator
            f["operator"] = True
    for key in [k for k, f in flights.items() if now - f["last_seen"] >= 86400]:
        del flights[key]


def drone_summary(d, position="latest", operator="latest"):
    """One drone in a short, predictable form. Positions are the newest known unless given."""
    track, faa = d.get("track") or [], d.get("faa") or {}
    if position == "latest":
        position = track[-1] if track else None
    if operator == "latest":
        operator = d.get("operator")
    return {
        "id": d["id"], "name": d.get("name") or "", "serial": d.get("serial") or "", "operator_id": d.get("operator_id") or "",
        "model": faa.get("model") or " ".join(x for x in (d.get("maker"), d.get("model")) if x), "model_certain": bool(faa.get("model_sure")),
        "registered_owners": faa.get("owners") or [],
        "first_seen": d.get("first_seen"), "last_seen": d["last_seen"], "flights_seen": (d.get("visits") or {}).get("count"),
        "position": {"lat": position[1], "lon": position[2], "height_m": position[3], "time": position[0]} if position else None,
        "operator_position": {"lat": operator[0], "lon": operator[1], "is_takeoff_point": bool(d.get("operator_is_takeoff"))} if operator else None,
    }


class EventLog:
    """A numbered list of events in a small database. Readers pass the last number they saw."""
    def __init__(self, path):
        self.changed, self.waiting = threading.Condition(), 0
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript("create table if not exists events(id integer primary key autoincrement, time integer, type text, data text);"
                              "create table if not exists state(key text primary key, value text)")
        row = self.db.execute("select value from state where key='flights'").fetchone()
        self.flights = json.loads(row[0]) if row else {}
        self.saved, self.recent = json.dumps(self.flights), []

    def add(self, kind, data, at=None):
        with self.changed:
            with self.db:
                cur = self.db.execute("insert into events(time, type, data) values(?,?,?)", (int(at or time.time()), kind, json.dumps(data)))
                self.db.execute("delete from events where id <= ?", (cur.lastrowid - KEEP,))
            self.changed.notify_all()

    def watch_drones(self, drones, now):
        for kind, d, flight, position, operator in new_flights(self.flights, drones, now):
            self.recent = [t for t in self.recent if now - t < BURST_WINDOW]
            if len(self.recent) < BURST:
                self.recent.append(now)
                self.add("drone.detected" if kind == "detected" else "drone.operator_located", drone_summary(d, position, operator), now)
                if len(self.recent) == BURST:
                    self.add("drone.flood", {"message": "Many drones at once, which can mean faked broadcasts. Drone events pause for up to 10 minutes"}, now)
        text = json.dumps(self.flights)
        if text != self.saved:
            with self.changed, self.db:
                self.db.execute("insert or replace into state values('flights', ?)", (text,))
            self.saved = text

    def _rows(self, after, types, limit):
        latest = self.db.execute("select coalesce(max(id), 0) from events").fetchone()[0]
        reset = after is not None and after > latest  # the feed was started again, so old numbers mean nothing
        match, args = "", []
        if types:
            match = " and (" + " or ".join("type = ? or substr(type, 1, ?) = ?" for _ in types) + ")"
            args = [x for t in types for x in (t, len(t) + 1, t + ".")]
        if after is None:
            rows = self.db.execute(f"select id, time, type, data from events where 1=1{match} order by id desc limit ?", (*args, limit)).fetchall()[::-1]
        else:
            rows = self.db.execute(f"select id, time, type, data from events where id > ?{match} order by id limit ?", (0 if reset else after, *args, limit)).fetchall()
        more = after is not None and len(rows) == limit
        return {"events": [{"id": i, "time": t, "type": k, "data": json.loads(d)} for i, t, k, d in rows],
                "cursor": rows[-1][0] if more else latest, "more": more, "reset": reset}

    def read(self, after=None, types=(), limit=50, wait=0):
        """Events after a number, oldest first, waiting up to `wait` seconds for one. Without a number: the newest ones."""
        end = time.monotonic() + wait
        with self.changed:
            result = self._rows(after, types, limit)
            if result["events"] or after is None or self.waiting >= MAX_WAITING:
                return result
            self.waiting += 1
            try:
                while not result["events"] and (left := end - time.monotonic()) > 0:
                    self.changed.wait(left)
                    result = self._rows(after, types, limit)
            finally:
                self.waiting -= 1
            return result
