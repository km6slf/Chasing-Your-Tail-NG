"""Optional: sends a message when CYT hears a drone.

Posts {"text": "..."} as JSON to NOTIFY_URL, with a bearer token from TOKEN_FILE if set. Connect that to whatever sends
your messages (a chat bot, ntfy bridge, Home Assistant webhook and so on).
One message per flight: a drone silent for 30 minutes counts as a new flight. Text from the radio is never trusted:
only letters, digits and dashes of an ID reach the message, because broadcasts are easy to fake.
During quiet hours (a setting on the web page) messages wait, and one summary follows when they end.
Model and registered owner come from the local FAA copy (faa.py), names from the web page.
"""
import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime

import faa

HERE = os.path.dirname(os.path.abspath(__file__))
CYT = os.environ.get("CYT_URL", "http://127.0.0.1:8088")
NOTIFY = os.environ.get("NOTIFY_URL", "")
PAGE = os.environ.get("PAGE_URL", "")  # link to the web page, added to messages
KEY_FILE = os.environ.get("KEY_FILE", os.path.join(HERE, ".cyt_admin_key"))
TOKEN_FILE = os.environ.get("TOKEN_FILE", "")
STATE = os.environ.get("STATE_FILE", os.path.join(HERE, "drone_alerts_state.json"))
BEAT = os.environ.get("BEAT_FILE", "")  # touched after each successful check, for health checks
POLL, WAIT, FRESH, NEW_FLIGHT = 5, 20, 120, 30 * 60   # seconds
BURST, BURST_WINDOW = 5, 10 * 60                      # a flood of fake drones must not flood your messages
SUMMARY = 10                                          # drones listed in the summary after quiet hours


def safe(v):
    return re.sub(r"[^A-Za-z0-9-]", "", str(v or ""))[:40]


def clock(t):
    return datetime.fromtimestamp(t).strftime("%-I:%M %p")


def clean_name(d):
    return " ".join(str(d.get("name") or "").split())[:60]


def model(d):
    info = d.get("faa") or {}
    return f"{'' if info.get('model_sure') else 'probably '}{info['model']}" if info.get("model") else ""


def spot(p):
    return f"{p[0]:.6f}, {p[1]:.6f}"


class Alerts:
    def __init__(self, send, state=None):
        self.send = send
        self.state = state or {"flights": {}, "sent": [], "flood": False}

    def _flight(self, d):
        """The saved flight for this drone, also when its ID arrived after its radio address."""
        flights = self.state["flights"]
        for key, f in flights.items():
            if key == d["id"] or set(f["macs"]) & set(d["macs"]):
                if key != d["id"]:
                    flights[d["id"]] = flights.pop(key)
                return f
        return None

    def check(self, drones, now, quiet=False):
        if not quiet:
            self._summary()
        for d in drones:
            f = self._flight(d)
            if f is None or d["last_seen"] - f["last_seen"] > NEW_FLIGHT:
                if now - d["last_seen"] > FRESH:
                    continue
                f = self.state["flights"][d["id"]] = {"start": now, "sent": False, "operator": False}
            f.update(last_seen=d["last_seen"], macs=d["macs"])
            since = f["start"] - 60  # ignore positions left over from an earlier flight
            drone = next((p for p in reversed(d.get("track") or []) if p[0] >= since), None)
            operator = d.get("operator") if d.get("operator_seen", 0) >= since else None
            if not f["sent"]:
                if (drone and operator and d.get("serial")) or now - f["start"] >= WAIT:
                    if quiet:
                        self._hold(d, f["start"], operator)
                    else:
                        self._deliver(self.message(d, drone, operator, f["start"]), now)
                    f.update(sent=True, operator=bool(operator))
            elif operator and not f["operator"]:
                if quiet:
                    self._hold(d, f["start"], operator)
                else:
                    self._deliver(self.message(d, drone, operator, f["start"], "📍 Operator location now known"), now)
                f["operator"] = True
        self.state["flights"] = {k: f for k, f in self.state["flights"].items() if now - f["last_seen"] < 86400}

    def _hold(self, d, start, operator):
        """Remember a flight heard during quiet hours. Every flight counts, but only the first few are listed."""
        s = self.state
        held = s.setdefault("held", [])
        entry = next((h for h in held if h["start"] == start and set(h["macs"]) & set(d["macs"])), None)
        if entry is None:
            s["held_count"] = s.get("held_count", 0) + 1
            if len(held) >= SUMMARY:
                return
            entry = {"start": start, "macs": d["macs"]}
            held.append(entry)
        what = ", ".join(x for x in (clean_name(d), model(d)) if x)
        entry["text"] = f"{clock(start)}: {what or 'Drone ' + (safe(d.get('serial')) or 'without a serial number')}. Operator: " + (
            spot(operator) + (" (takeoff point)" if d.get("operator_is_takeoff") else "") if operator else "not broadcast")

    def _summary(self):
        count, held = self.state.get("held_count", 0), self.state.get("held", [])
        if not count:
            return
        more = count - len(held)
        self.send("\n".join([f"🛸 {count} drone flight{'s' if count > 1 else ''} during quiet hours", *(h["text"] for h in held),
                             *([f"And {more} more"] if more else []), *([f"Map: {PAGE}#Drones"] if PAGE else [])]))
        self.state.update(held=[], held_count=0)

    def _deliver(self, text, now):
        s = self.state
        s["sent"] = [t for t in s["sent"] if now - t < BURST_WINDOW]
        if len(s["sent"]) < BURST:
            self.send(text)
            s["flood"] = False
        elif not s["flood"]:
            self.send("🛸 Many drones are being reported at once, which can mean faked broadcasts. "
                      "Individual alerts are paused until it calms down." + (f"\nMap: {PAGE}#Drones" if PAGE else ""))
            s["flood"] = True
        else:
            return
        s["sent"].append(now)

    @staticmethod
    def message(d, drone, operator, start, title="🛸 Drone detected"):
        height = f" ({round(drone[3] * 3.28084)} ft up)" if drone and drone[3] is not None else ""
        where = " (takeoff point, not live)" if d.get("operator_is_takeoff") else ""
        name, info, v = clean_name(d), d.get("faa") or {}, d.get("visits") or {}
        owners = "; ".join(f"{o['name']}, {o['place']} ({o['n']}{', government' if o['government'] else ''})" for o in info.get("owners", []))
        past, seen = v.get("count", 0) - 1, None
        if past > 0:
            seen = f"Seen before: {past} time{'s' if past > 1 else ''}, last {datetime.fromtimestamp(v['previous']).strftime('%a %b %-d, %-I:%M %p')}"
            if operator and v.get("operator_known") and v.get("same_spot") is not None:
                seen += f". Operator near this spot in {v['same_spot']} of {v['operator_known']}"
        return "\n".join(x for x in [
            f"{title} at {clock(start)}" + (f": {name}" if name else ""),
            f"Model: {model(d)}" if model(d) else None,
            f"Drone location: {spot(drone[1:3])}{height}" if drone else "Drone location: not broadcast",
            f"Operator location: {spot(operator)}{where}" if operator else "Operator location: not broadcast",
            f"Operator ID: {safe(d.get('operator_id')) or 'not broadcast'}",
            f"Drone serial: {safe(d.get('serial')) or 'not broadcast'}",
            f"Registered owner: {owners}" if owners else "Registered owner: not in the public FAA list",
            seen or ("First time seen" if v.get("count") == 1 else None),
            f"Live map: {PAGE}#Drones" if PAGE else None] if x)


def notify(text):
    headers = {"Content-Type": "application/json"}
    if TOKEN_FILE:
        with open(TOKEN_FILE) as f:
            headers["Authorization"] = f"Bearer {f.read().strip()}"
    req = urllib.request.Request(NOTIFY, data=json.dumps({"text": text}).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=30) as r:
        r.read()
    print("alert sent", flush=True)


def fetch():
    with open(KEY_FILE) as f:
        key = f.read().strip()
    with urllib.request.urlopen(urllib.request.Request(CYT + "/api/admin/drones?hours=1", headers={"X-API-Key": key}), timeout=15) as r:
        return json.load(r)


def main():
    if not NOTIFY:
        sys.exit("Set NOTIFY_URL to the address that should receive the messages")
    try:
        with open(STATE) as f:
            state = json.load(f)
    except FileNotFoundError:
        state = None
    alerts, problem, saved = Alerts(notify, state), "", None
    print("watching for drones", flush=True)
    while True:
        try:
            r = fetch()
            try:
                alerts.check(faa.enrich(r)["drones"], r["now"], r.get("quiet", False))
            finally:  # a failed send is retried, but alerts already sent must not repeat
                text = json.dumps(alerts.state)
                if text != saved:
                    with open(STATE + ".tmp", "w") as f:
                        f.write(text)
                    os.replace(STATE + ".tmp", STATE)
                    saved = text
            if BEAT:
                open(BEAT, "w").close()
            if problem:
                print("working again", flush=True)
            problem = ""
        except Exception as e:  # keep watching through any outage; the health check reports it
            if type(e).__name__ != problem:
                problem = type(e).__name__
                print(f"problem: {e}", file=sys.stderr, flush=True)
        time.sleep(POLL)


if __name__ == "__main__":
    main()
