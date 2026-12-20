"""Drone tracking and radio switching against a fake Kismet. test_drones.json is what Kismet 2026-10-R1 decoded from the made-up flights in make_rid_pcap.py."""
import copy, http.server, json, logging, pathlib, shutil, sys, tempfile, threading, time
sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import cyt_drones as c
from kismet_client import KismetClient
tmp = pathlib.Path(tempfile.mkdtemp(prefix="cyt-drones-")); (tmp / "conf").write_text("httpd_username=u\nhttpd_password=p=1\n")
FULL = ["1", "6", "6HT40+", "11", "36", "149"]
K = {"hop": list(FULL), "rate": 5.0, "devices": [], "tunes": 0, "auth": set(), "running": 1}
class Fake(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def out(self, o):
        b = json.dumps(o).encode(); self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        K["auth"].add(self.headers["Authorization"])
        self.out([{"kismet.datasource.running": 1, "kismet.datasource.channels": ["1090MHz"], "kismet.datasource.uuid": "A"},
                  {"kismet.datasource.running": K["running"], "kismet.datasource.name": "wifi", "kismet.datasource.channels": FULL, "kismet.datasource.uuid": "W", "kismet.datasource.hop_channels": K["hop"], "kismet.datasource.hop_rate": K["rate"]}])
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if "set_channel" in self.path:
            assert "/by-uuid/W/" in self.path; K["hop"], K["rate"] = body["channels"], body["rate"]; K["tunes"] += 1; return self.out({})
        self.out(K["devices"])
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake); threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_port}"; opts = {}; log = logging.getLogger("t"); log.addHandler(logging.NullHandler()); log.propagate = False
ks = {"url": URL}
def watch(): return c.DroneWatch(str(tmp), lambda: opts, log, KismetClient(lambda: ks, str(tmp / "conf")))
n = 0
def ok(x, label):
    global n
    if not x: sys.exit(f"FAIL: {label}")
    n += 1
try:
    raw = json.load(open(pathlib.Path(__file__).with_name("test_drones.json"))); now = int(time.time())
    def shift(dev, dt):
        s = json.loads(json.dumps(dev)); s["kismet.device.base.last_time"] = now + dt
        for i, t in enumerate(s["uav.device"]["uav.telemetry_history"]): t["uav.telemetry.timestamp"] = now + dt - 1 + i
        return s
    a, b = (shift(r, -10) for r in sorted(raw, key=lambda r: r["kismet.device.base.macaddr"]))
    w = watch(); K["devices"] = [{"kismet.device.base.macaddr": "AA:AA:AA:AA:AA:AA", "uav.device": 0}]; w.poll(); ok(not w.drones, "ordinary devices are skipped")
    # position first, ID later
    early = copy.deepcopy(a); early["uav.device"]["uav.serialnumber"] = ""; early["uav.device"]["uav.remoteid"].pop("uav.remoteid.serial_number")
    K["devices"] = [early]; w.poll(); ok(list(w.drones) == ["60:60:1F:AA:00:01"], "tracked by address before its ID")
    K["devices"] = [shift(a, -5), b]; w.poll(); d = w.drones
    ok(set(d) == {"TESTDRONE0000001", "TESTDRONE0000002"} and len(d["TESTDRONE0000001"]["track"]) == 4, "ID arrives, track kept")
    ok(d["TESTDRONE0000001"]["color"] != d["TESTDRONE0000002"]["color"], "different colors")
    ok(d["TESTDRONE0000001"]["operator"] == [40.428, -105.613] and "takeoff" not in d["TESTDRONE0000001"] and d["TESTDRONE0000002"]["operator_is_takeoff"], "operator and takeoff"); ok(d["TESTDRONE0000001"]["operator_seen"] == d["TESTDRONE0000001"]["last_seen"], "operator time")
    w.poll(); ok(len(d["TESTDRONE0000001"]["track"]) == 4, "no duplicate points")
    moved = shift(a, -1); moved["kismet.device.base.macaddr"] = "62:00:00:00:00:09"; K["devices"] = [moved]; w.poll()
    ok(len(d) == 2 and len(d["TESTDRONE0000001"]["macs"]) == 2, "same serial on a new address is the same drone")
    k = "TESTDRONE0000001"; ok(len(w.flights) == 2 and w.visits(k)["count"] == 1 and w.visits(k)["previous"] is None, "one flight so far")
    real = w.flights[k][-1]; w.flights[k] = [[now - 9000, now - 8900, 40.4281, -105.6131], [now - 7000, now - 6900, 40.5, -105.6], [now - 5000, now - 4900, None, None], real]
    v = w.visits(k); ok(v == {"count": 4, "previous": now - 5000, "operator_known": 2, "same_spot": 1}, f"visits {v}")
    w._note_flight(k, real[1] + 1700, None); ok(len(w.flights[k]) == 4, "short gap"); w._note_flight(k, w.flights[k][-1][1] + 1900, None); ok(len(w.flights[k]) == 5 and w.visits(k)["same_spot"] is None, "new flight, operator not heard yet")
    w.set_name(k, "Test one"); s = next(x for x in w.snapshot(24)["drones"] if x["id"] == k); ok(s["name"] == "Test one" and s["visits"]["count"] == 5, "snapshot has name and visits")
    w._save(); w3 = watch(); ok(w3.drones == d and w3.names == w.names and w3.flights == w.flights, "survives a restart")
    w3.flights = {}; (tmp / "drone_known.json").unlink(); ok(watch().visits("TESTDRONE0000002")["count"] == 1, "flights seeded from older data")
    for bad in ([0, 0], [200, 33], [None, 1], "x", [float("nan"), 1], []): ok(c.position({"kismet.common.location.geopoint": bad}) is None, f"bad position {bad}")
    ok(c.position({"kismet.common.location.geopoint": [-105.6, 40.4]}) == (40.4, -105.6), "lon/lat order")
    junk = copy.deepcopy(b); junk["uav.device"].update({"uav.remoteid": 5, "uav.telemetry_history": [5, None], "uav.last_telemetry": [], "uav.serialnumber": 7}); junk["kismet.device.base.macaddr"] = "02:00:00:00:00:01"
    K["devices"] = [junk, {"uav.device": {}}, shift(b, 0)]; w.poll(); ok(d["TESTDRONE0000002"]["last_seen"] == now, "a malformed record does not stop the others")
    c.MAX_DRONES = 5; K["devices"] = [dict(copy.deepcopy(junk), **{"kismet.device.base.macaddr": f"02:00:00:00:01:{i:02X}"}) for i in range(20)]; w.poll(); ok(len(w.drones) == 5, "flood is capped"); c.MAX_DRONES = 500
    colors = [x["color"] for x in w.drones.values()]; ok(len(set(colors)) == len(colors), "colors stay unique")
    ok(len(w.snapshot(24)["drones"]) == 5, "snapshot"); w.clear(); ok(not w.drones and not w.macs, "clear")
    # radio
    w = watch(); w._apply(); ok(K["tunes"] == 0, "normal mode never touches the radio")
    w.set_mode(True); ok(K["hop"] == ["6", "149"] and K["rate"] == 1, "drone channels"); t = K["tunes"]
    w._apply(); ok(K["tunes"] == t, "no needless retuning")
    K["hop"], K["rate"] = list(FULL), 5.0; w._apply(); ok(K["hop"] == ["6", "149"] and w.mode["saved"]["channels"] == FULL, "reapplied after a Kismet restart")
    w2 = watch(); ok(w2.mode["enabled"], "mode survives a CYT restart"); opts["channels"] = ["6", "11", "bogus"]; w2._apply(); ok(K["hop"] == ["6", "11"] and w2.mode["saved"]["channels"] == FULL, "channel setting; normal list not overwritten"); opts.clear()
    w2.set_mode(False); ok(K["hop"] == FULL and K["rate"] == 5 and w2.mode["saved"] is None, "normal channels restored")
    w2.set_mode(True, 1); w2.mode["until"] = time.time() - 1; w2._apply(); ok(K["hop"] == FULL and not w2.mode["enabled"], "timer switches back")
    w2.set_mode(True); ks["url"] = "http://127.0.0.1:1"
    try: w2.set_mode(False); ok(False, "down")
    except c.DroneError: ok(w2.public_mode()["switching_back"], "Kismet down: reported, still pending")
    ks["url"] = URL; w2._apply(); ok(K["hop"] == FULL and w2.error == "", "switches back once Kismet returns")
    w2.set_mode(True); w2.mode["saved"].update(uuid="OTHER", channels=["1"]); t = K["tunes"]; w2._apply(); ok(w2.mode["saved"]["uuid"] == "W", "another radio's channel list is not kept")
    w2.mode["saved"].update(uuid="OTHER"); w2.mode["enabled"] = False; t = K["tunes"]; w2._apply(); ok(K["tunes"] == t and w2.mode["saved"] is None, "another radio's channels are never sent to this one"); K["hop"], K["rate"] = list(FULL), 5.0
    K["running"] = 0
    try: w2._apply(); ok(False, "radio")
    except c.DroneError: ok(True, "radio missing")
    # extra turns for channels with a drone
    K["running"] = 1; K["hop"], K["rate"] = list(FULL), 5.0; (tmp / "drone_mode.json").unlink(missing_ok=True); opts["channels"] = ["1", "6", "11", "36", "149"]
    ok(c.scan_list(["1", "6", "11"], []) == ["1", "6", "11"] and c.scan_list(["6"], ["6"]) == ["6"] and c.scan_list(["6", "149"], ["6", "149"]) == ["6", "149"], "plain scan")
    ok(c.scan_list(["1", "6", "11"], ["6"]) == ["6", "1", "6", "11"], "every other turn"); l = c.scan_list([str(i) for i in range(1, 40)], ["6", "9"])
    ok(len(l) == 74 and set(l) == {str(i) for i in range(1, 40)} and l[::2].count("6") in (18, 19) and l[:6] == ["6", "1", "9", "2", "6", "3"], "two drone channels share turns, none is dropped")
    big = c.scan_list(["1", "2", "3", "4", "5"], ["1", "2", "3", "4"]); ok(set(big) == {"1", "2", "3", "4", "5"}, "more drone channels than others")
    w = watch(); w.clear(); w.set_mode(True); ok(K["hop"] == opts["channels"], "all chosen channels"); ok(not w._focus_due(), "nothing to focus on")
    def on(ch, mac, ident, dt=0): x = shift(a, dt); x["kismet.device.base.macaddr"], x["kismet.device.base.channel"] = mac, ch; x["uav.device"]["uav.serialnumber"] = ident; x["uav.device"]["uav.remoteid"]["uav.remoteid.serial_number"] = ident; return x
    K["devices"] = [on("6HT40+", "02:00:00:00:02:01", "F1", -3)]; w.poll(); ok(w._focus_due(), "new drone channel noticed"); w._apply(); ok(w.focus == ["6"] and K["hop"] == ["6", "1", "6", "11", "6", "36", "6", "149"], "drone channel gets every other turn")
    t = K["tunes"]; w._apply(); ok(K["tunes"] == t and not w._focus_due(), "no retuning while nothing changes")
    m = w.public_mode()["radio"]; ok(m["focus"] == ["6"] and sorted(m["hop_channels"]) == sorted(opts["channels"]), "page gets each channel once")
    K["devices"] = [on("11", "02:00:00:00:02:01", "F1", -1)]; w.poll(); w._apply(); ok(w.focus == ["6"], "a stray report does not move a drone")
    K["devices"] = [on("149", "02:00:00:00:02:02", "F2")]; w.poll(); ok(w._focus_due(), "second drone"); w._apply(); ok(w.focus == ["6", "149"] and K["hop"] == ["6", "1", "149", "11", "6", "36"], "second channel joins")
    w.heard_on["F1"][1] -= 60; K["devices"] = [on("36", "02:00:00:00:02:01", "F1", 1)]; w.poll(); w._apply(); ok(w.focus == ["149", "36"], "a drone that really changed channel is followed")
    w.heard_on["F2"][1] = now - 400; w._apply(); ok(w.focus == ["36"], "silent channel dropped"); w.heard_on.clear(); w._apply(); ok(w.focus == [] and K["hop"] == opts["channels"], "back to the even scan")
    c.FOCUS_MAX = 2; w.heard_on = {"real": ["6", time.time() - 9]}; w._apply(); w.heard_on.update({f"f{i}": [ch, time.time()] for i, ch in enumerate(["1", "11", "36", "149"])}); w._apply(); ok("6" in w.focus and len(w.focus) == 2 and not w._focus_due(), "fakes can't push out a channel in use"); c.FOCUS_MAX = 4
    w.heard_on = {"x": ["44", time.time()]}; w._apply(); ok(w.focus == [] and not w._focus_due(), "channels that were not chosen are ignored")
    K["devices"] = [on("6", "02:00:00:00:02:03", "OLD", -900)]; w.heard_on = {}; w.poll(); ok(not w.heard_on, "old news gives no extra turns")
    w.heard_on = {"x": ["6", time.time()]}; w._apply(); w.set_mode(False); ok(K["hop"] == FULL and w.focus == [] and not w._focus_due(), "switching off restores the normal list"); opts.clear()
    ok(K["auth"] == {"Basic dTpwPTE="}, "login read from Kismet's config")
    print(f"drones: all {n} checks passed")
finally: shutil.rmtree(tmp, ignore_errors=True)
