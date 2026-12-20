"""Drone detection for CYT Home: retunes Kismet's Wi-Fi radio and keeps drone and operator positions.

Kismet decodes the broadcasts (Remote ID over Wi-Fi, DJI DroneID, known drone Wi-Fi names). This module asks Kismet for
recently heard devices every few seconds, keeps their tracks, and switches the radio between its normal channel list and
a short drone list. Positions are whatever the drone broadcasts; nothing in them is verified.
"""
import copy
import json
import math
import os
import re
import threading
import time

from kismet_client import KismetError

DEFAULTS = {"channels": ["6", "149"], "hop_rate": 1, "keep_days": 7, "quiet_enabled": False, "quiet_start_hour": 22, "quiet_end_hour": 7}
POLL_SECONDS = 3
MAX_TRACK = 2000
FLIGHT_GAP = 30 * 60   # silent this long means the next signal is a new flight
SAME_SPOT = 150        # metres
FOCUS_SECONDS = 5 * 60  # a drone's channel keeps its extra turns until the drone has been silent this long
FOCUS_STRAY = 30        # heard on another channel: believed only after this long without hearing it on its own
FOCUS_MAX = 4           # channels with extra turns; more would leave each one waiting too long, and fakes could fill the list
MAX_KNOWN = 2000
MAX_DRONES = 500  # broadcasts are easy to fake, so a flood must not fill the disk
UA_TYPES = ["", "Aeroplane", "Helicopter or multirotor", "Gyroplane", "Hybrid lift", "Ornithopter", "Glider", "Kite", "Free balloon",
            "Captive balloon", "Airship", "Parachute", "Rocket", "Tethered aircraft", "Ground obstacle", "Other"]
STATUS = ["", "On the ground", "Airborne", "Emergency", "Remote ID failure"]
FIELDS = ["kismet.device.base.macaddr", "kismet.device.base.last_time", "kismet.device.base.first_time", "kismet.device.base.channel",
          "kismet.device.base.signal/kismet.common.signal.last_signal", "uav.device"]


class DroneError(KismetError):
    """A problem to show to the person using the page."""


def position(loc):
    """(lat, lon) from a Kismet location, or None when missing or impossible. Kismet stores [lon, lat]."""
    point = loc.get("kismet.common.location.geopoint") if isinstance(loc, dict) else None
    try:
        lon, lat = float(point[0]), float(point[1])
    except (TypeError, ValueError, IndexError, KeyError):
        return None
    if not (math.isfinite(lat) and math.isfinite(lon)) or abs(lat) > 90 or abs(lon) > 180 or (abs(lat) < 1e-6 and abs(lon) < 1e-6):
        return None
    return round(lat, 7), round(lon, 7)


def metres(a, b):
    north = (a[0] - b[0]) * 111195
    east = (a[1] - b[1]) * 111195 * math.cos(math.radians(a[0]))
    return math.hypot(north, east)


def number(v, digits=1):
    return round(float(v), digits) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def words(v, longest=80):
    return re.sub(r"[\x00-\x1f\x7f]", "", v).strip()[:longest] if isinstance(v, str) else ""


def scan_list(channels, focus):
    """The order the radio visits channels in. Channels with a drone take every other turn, the full scan takes the rest:
    6, 1, 6, 2, 6, 3 ... With several drone channels they share their turns: 6, 1, 149, 2, 6, 3, 149, 4 ..."""
    focus = [c for c in focus if c in channels]
    rest = [c for c in channels if c not in focus]
    if not focus or not rest:
        return list(channels)
    turns = max(len(rest), len(focus))
    return [c for i in range(turns) for c in (focus[i % len(focus)], rest[i % len(rest)])]


class DroneWatch:
    def __init__(self, folder, settings, logger, kismet):
        self.settings = settings  # function returning the current "drone" settings
        self.log, self.kismet = logger, kismet
        self.last_ok = 0  # when Kismet last answered
        self.data_path = os.path.join(folder, "drones.json")
        self.mode_path = os.path.join(folder, "drone_mode.json")
        self.known_path = os.path.join(folder, "drone_known.json")
        self.lock = threading.Lock()
        self.mode_lock = threading.Lock()
        self.drones = self._read(self.data_path, {})
        known = self._read(self.known_path, {})
        self.names = known.get("names", {})      # names given by the user, by drone ID
        self.flights = known.get("flights", {})  # drone ID -> [[start, end, operator lat, operator lon], ...], kept a year
        for k, d in self.drones.items():         # drones tracked before flights were counted
            if k not in self.flights:
                for at in [p[0] for p in d["track"]] or [d["first_seen"]]:
                    self._note_flight(k, int(at), None)
                self._note_flight(k, d["last_seen"], d.get("operator"))
        self.mode = {"enabled": False, "until": None, "since": None, "saved": None, **self._read(self.mode_path, {})}
        self.radio = {}
        self.heard_on = {}  # drone ID -> [channel, when last heard there]
        self.focus = []     # channels with extra turns, oldest first
        self.error = ""
        self.macs = {m: k for k, d in self.drones.items() for m in d.get("macs", [])}
        self.dirty, self.last_save = False, 0

    # ---- files ----
    def _read(self, path, default):
        try:
            with open(path) as f:
                data = json.load(f)
            return data if isinstance(data, dict) else default
        except FileNotFoundError:
            return default
        except (OSError, ValueError) as e:
            self.log.warning(f"Could not read {path}: {e}")
            return default

    def _write(self, path, data):
        with open(path + ".tmp", "w") as f:
            json.dump(data, f)
        os.replace(path + ".tmp", path)

    def option(self, name):
        return (self.settings() or {}).get(name, DEFAULTS[name])

    # ---- Kismet ----
    def _wifi_source(self):
        for s in self.kismet.request("/datasource/all_sources.json"):
            if s.get("kismet.datasource.running") and "6" in (s.get("kismet.datasource.channels") or []):
                return {"uuid": s["kismet.datasource.uuid"], "name": s.get("kismet.datasource.name", ""),
                        "channels": s["kismet.datasource.channels"], "hop_channels": s.get("kismet.datasource.hop_channels") or [],
                        "hop_rate": s.get("kismet.datasource.hop_rate") or 5}
        raise DroneError("Kismet has no running Wi-Fi radio")

    def _tune(self, source, channels, rate):
        self.kismet.request(f"/datasource/by-uuid/{source['uuid']}/set_channel.cmd", {"channels": channels, "rate": rate})

    # ---- mode ----
    def set_mode(self, enabled, hours=None):
        with self.mode_lock:
            now = int(time.time())
            self.mode.update(enabled=enabled, since=now if enabled else None, until=int(now + hours * 3600) if enabled and hours else None)
            self._write(self.mode_path, self.mode)
            self.log.info(f"Drone detection {'on' if enabled else 'off'}")
            try:
                self._apply()
            except (KismetError, OSError, ValueError, KeyError) as e:
                self.error = f"Kismet did not change channels ({e}); retrying"
                raise DroneError(f"{e}. CYT will keep trying to switch the radio.")

    def _apply(self):
        """Make the radio match the chosen mode. Runs regularly, because a Kismet restart resets its channels."""
        if self.mode["enabled"] and self.mode["until"] and time.time() >= self.mode["until"]:
            self.mode.update(enabled=False, until=None, since=None)
            self._write(self.mode_path, self.mode)
            self.log.info("Drone detection time is up; returning to normal scanning")
        source = self._wifi_source()
        if self.mode["enabled"]:
            chosen = [c for c in self.option("channels") if c in source["channels"]]
            if not chosen:
                raise DroneError("The Wi-Fi radio supports none of the chosen drone channels")
            self._refocus(chosen)
            wanted = scan_list(chosen, self.focus)
            rate = self.option("hop_rate")
            if not self.mode["saved"] or self.mode["saved"].get("uuid", source["uuid"]) != source["uuid"]:  # none yet, or another radio's
                self.mode["saved"] = {"uuid": source["uuid"], "channels": source["hop_channels"] or source["channels"], "rate": source["hop_rate"]}
                self._write(self.mode_path, self.mode)
            if source["hop_channels"] != wanted or abs(source["hop_rate"] - rate) > 0.01:
                self._tune(source, wanted, rate)
                source = self._wifi_source()
        else:
            self.focus = []
        if not self.mode["enabled"] and self.mode["saved"]:
            saved = self.mode["saved"]
            same = saved.get("uuid", source["uuid"]) == source["uuid"]
            if same:
                self._tune(source, saved["channels"], saved["rate"])
                source = self._wifi_source()
            if not same or source["hop_channels"] == saved["channels"]:
                self.mode["saved"] = None
                self._write(self.mode_path, self.mode)
        self.radio = {"name": source["name"], "hop_channels": source["hop_channels"], "hop_rate": source["hop_rate"], "channels": source["channels"]}
        self.error = ""

    def _refocus(self, chosen):
        """Update which channels get extra turns. A channel in use keeps its place, so a flood of fakes can't push it out."""
        now = time.time()
        with self.lock:
            self.heard_on = {k: v for k, v in self.heard_on.items() if now - v[1] < FOCUS_SECONDS}
            live = [c for c, _ in sorted(self.heard_on.values(), key=lambda v: v[1], reverse=True) if c in chosen]
        focus = [c for c in self.focus if c in live]
        for c in live:
            if c not in focus and len(focus) < FOCUS_MAX:
                focus.append(c)
        if focus != self.focus:
            self.log.info(f"Drone channels checked more often: {', '.join(focus) or 'none'}")
            self.focus = focus

    def _heard(self, key, channel, seen):
        """Remember which channel a drone uses. Strong signals leak into neighbouring channels, so one stray report doesn't move it."""
        channel = re.match(r"\d*", channel).group()  # "6HT40+" is channel 6
        if not channel or time.time() - seen >= FOCUS_SECONDS:
            return
        was = self.heard_on.get(key)
        if not was or was[0] == channel or seen - was[1] > FOCUS_STRAY:
            self.heard_on[key] = [channel, max(seen, was[1]) if was and was[0] == channel else seen]

    def _focus_due(self):
        """Is a drone using a channel that has no extra turns yet, with room for it?"""
        with self.lock:
            used = {c for c, at in self.heard_on.values() if time.time() - at < FOCUS_SECONDS}
        return self.mode["enabled"] and len(self.focus) < FOCUS_MAX and bool(used & set(self.option("channels")) - set(self.focus))

    # ---- tracking ----
    def poll(self):
        found = self.kismet.request("/devices/last-time/-20/devices.json", {"fields": FIELDS})
        self.last_ok = time.time()
        with self.lock:
            for dev in found:
                if isinstance(dev.get("uav.device"), dict):
                    try:
                        self._update(dev)
                    except (KeyError, TypeError, ValueError) as e:
                        self.log.debug(f"Skipped a drone record: {e}")
            self._prune()
            if self.dirty and time.time() - self.last_save > 30:
                self._save()

    def _save(self):
        self._write(self.data_path, self.drones)
        self._write(self.known_path, {"names": self.names, "flights": self.flights})
        self.dirty, self.last_save = False, time.time()

    def _note_flight(self, key, seen, operator):
        past = self.flights.setdefault(key, [])
        if not past or seen - past[-1][1] > FLIGHT_GAP:
            past.append([seen, seen, None, None])
            del past[:-200]
        past[-1][1] = max(seen, past[-1][1])
        if operator:
            past[-1][2:] = list(operator)

    def visits(self, key):
        past = self.flights.get(key) or []
        now, before = (past[-1], past[:-1]) if past else (None, [])
        spots = [f for f in before if f[2] is not None]
        return {"count": len(past), "previous": before[-1][0] if before else None, "operator_known": len(spots),
                "same_spot": sum(metres(f[2:], now[2:]) < SAME_SPOT for f in spots) if now and now[2] is not None else None}

    def set_name(self, key, name):
        key, name = words(key, 64), " ".join(words(name, 60).split())
        if not key:
            raise DroneError("Enter the drone's serial number")
        with self.lock:
            if name:
                if key not in self.names and len(self.names) >= 500:
                    raise DroneError("The list of named drones is full")
                self.names[key] = name
            else:
                self.names.pop(key, None)
            self._save()

    def _prune(self):
        cutoff = time.time() - self.option("keep_days") * 86400
        old = [k for k, d in self.drones.items() if d["last_seen"] < cutoff]
        if len(self.drones) - len(old) > MAX_DRONES:
            old += sorted((k for k in self.drones if k not in old), key=lambda k: self.drones[k]["last_seen"])[:len(self.drones) - len(old) - MAX_DRONES]
        for k in old:
            self._forget(k)
        year_ago = time.time() - 365 * 86400
        stale = [k for k, f in self.flights.items() if k not in self.drones and f[-1][1] < year_ago]
        if len(self.flights) - len(stale) > MAX_KNOWN:
            rest = [k for k in self.flights if k not in stale and k not in self.drones and k not in self.names]
            stale += sorted(rest, key=lambda k: self.flights[k][-1][1])[:len(self.flights) - len(stale) - MAX_KNOWN]
        for k in stale:
            del self.flights[k]
            self.dirty = True

    def _forget(self, key):
        for m in self.drones.pop(key, {}).get("macs", []):
            self.macs.pop(m, None)
        self.heard_on.pop(key, None)
        self.dirty = True

    def _update(self, dev):
        uav, mac = dev["uav.device"], words(dev["kismet.device.base.macaddr"]).upper()
        rid = uav.get("uav.remoteid") if isinstance(uav.get("uav.remoteid"), dict) else {}
        serial = words(uav.get("uav.serialnumber")) or words(rid.get("uav.remoteid.serial_number"))
        ident = serial or words(rid.get("uav.remoteid.registration_id")) or words(rid.get("uav.remoteid.session_id")) or words(rid.get("uav.remoteid.utm_id"))
        key, known = ident or mac, self.macs.get(mac)
        if known and not ident:
            key = known
        elif known and known != key and known == mac and key not in self.drones:
            # positions often arrive before the ID: carry the track over
            self.drones[key] = self.drones.pop(known)
            self.drones[key]["id"] = key
            self.flights[key] = sorted(self.flights.get(key, []) + self.flights.pop(known, []))
            if known in self.heard_on:
                self.heard_on[key] = self.heard_on.pop(known)
        seen = int(dev["kismet.device.base.last_time"])
        d = self.drones.get(key)
        if d is None:
            used = {x["color"] for x in self.drones.values()}
            d = self.drones[key] = {"id": key, "color": next(i for i in range(len(used) + 1) if i not in used), "macs": [], "first_seen": seen, "track": [], "operator_track": []}
            self.log.warning(f"Drone detected: {key}")
        if mac not in d["macs"]:
            d["macs"] = (d["macs"] + [mac])[-10:]
        self.macs[mac] = key
        before = (d.get("last_seen"), len(d["track"]))
        d["last_seen"] = max(seen, d.get("last_seen", 0))
        kind = rid.get("uav.remoteid.ua_type")
        status = rid.get("uav.remoteid.status")
        for name, value in {
            "serial": serial, "registration": words(rid.get("uav.remoteid.registration_id")), "operator_id": words(rid.get("uav.remoteid.operator_id")),
            "description": words(rid.get("uav.remoteid.self_id")), "maker": words(uav.get("uav.manufacturer")), "model": words(uav.get("uav.model")),
            "source": words(uav.get("uav.match_type")), "transport": words(rid.get("uav.remoteid.transport")),
            "type": UA_TYPES[kind] if isinstance(kind, int) and 0 <= kind < len(UA_TYPES) else "",
            "channel": words(dev.get("kismet.device.base.channel")),
        }.items():
            if value:
                d[name] = value
        signal = dev.get("kismet.common.signal.last_signal")
        d["signal"] = signal if isinstance(signal, (int, float)) and signal < 0 else None
        d["status"] = STATUS[status] if isinstance(status, int) and 0 <= status < len(STATUS) else ""

        last = uav.get("uav.last_telemetry") if isinstance(uav.get("uav.last_telemetry"), dict) else {}
        entries = [t for t in (uav.get("uav.telemetry_history") or []) if isinstance(t, dict)] or [last]
        newest = d["track"][-1][0] if d["track"] else 0
        for t in entries:
            at, where = t.get("uav.telemetry.timestamp") or 0, position(t.get("uav.telemetry.location"))
            if where and at > newest:
                d["track"].append([round(at, 1), *where, number(t.get("uav.telemetry.height"))])
                newest = at
        del d["track"][:-MAX_TRACK]
        north, east = last.get("uav.telemetry.v_north") or 0, last.get("uav.telemetry.v_east") or 0
        d["speed"] = number(rid.get("uav.remoteid.speed_horizontal")) if rid else number(math.hypot(north, east)) if last else None
        d["climb"] = number(rid.get("uav.remoteid.speed_vertical")) if rid else number(last.get("uav.telemetry.v_up"))
        d["heading"] = number(rid.get("uav.remoteid.direction")) if rid else number(math.degrees(math.atan2(east, north)) % 360) if north or east else None
        d["height"] = number(rid.get("uav.remoteid.height")) if rid else number(last.get("uav.telemetry.height"))
        d["altitude"] = number(rid.get("uav.remoteid.altitude_geo")) if rid else None
        op, home = position(uav.get("uav.telemetry.app_location")), position(uav.get("uav.telemetry.home_location"))
        if op:
            d["operator"], d["operator_seen"] = list(op), seen
            # 0 means the drone sends its takeoff point in place of the operator's live position
            d["operator_is_takeoff"] = rid.get("uav.remoteid.operator_location_type") == 0 if rid else False
            if not d["operator_track"] or d["operator_track"][-1][1:] != list(op):
                d["operator_track"] = (d["operator_track"] + [[seen, *op]])[-200:]
        if home:
            d["takeoff"] = list(home)
        if before[0] is None or d["last_seen"] > before[0]:
            self._heard(key, words(dev.get("kismet.device.base.channel")), d["last_seen"])
            self._note_flight(key, d["last_seen"], op)
        if before != (d["last_seen"], len(d["track"])):
            self.dirty = True

    def snapshot(self, hours=24.0):
        cutoff = time.time() - hours * 3600
        with self.lock:
            drones = [{**copy.deepcopy(d), "name": self.names.get(k, ""), "visits": self.visits(k)} for k, d in self.drones.items() if d["last_seen"] >= cutoff]
            names = dict(self.names)
        drones.sort(key=lambda d: d["last_seen"], reverse=True)
        for d in drones:
            t = d["track"]
            if len(t) > 400:  # thin long tracks for the map, always keeping the newest point
                step = len(t) / 399
                d["track"] = [t[int(i * step)] for i in range(399)] + [t[-1]]
        return {"now": int(time.time()), "drones": drones, "names": names, "mode": self.public_mode()}

    def public_mode(self):
        m = self.mode
        return {"enabled": m["enabled"], "since": m["since"], "until": m["until"], "switching_back": bool(m["saved"] and not m["enabled"]),
                "radio": {**{k: v for k, v in self.radio.items() if k != "channels"}, "hop_channels": list(dict.fromkeys(self.radio.get("hop_channels", []))),
                          "focus": list(self.focus)}, "error": self.error}

    def clear(self):
        with self.lock:
            for k in list(self.drones):
                self._forget(k)
            self.flights.clear()  # names stay
            self._save()

    def supported_channels(self):
        return self.radio.get("channels") or self._wifi_source()["channels"]

    def run(self):
        next_check = 0
        while True:
            try:
                if time.time() >= next_check:
                    with self.mode_lock:
                        self._apply()
                    next_check = time.time() + 15
                self.poll()
                self.error = ""
                if self._focus_due():
                    next_check = 0  # a drone on a new channel: give it extra turns right away
            except Exception as e:  # this thread must outlive any Kismet problem
                message = str(e) if isinstance(e, KismetError) else f"No answer from Kismet ({type(e).__name__})"
                if message != self.error:
                    self.log.warning(f"Drone detection: {message}")
                self.error = message
                next_check = 0
                time.sleep(5)
            time.sleep(POLL_SECONDS)

    def start(self):
        threading.Thread(target=self.run, daemon=True).start()
