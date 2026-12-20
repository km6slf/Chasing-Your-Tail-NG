"""The event feed and the messages for other programs and AI agents. The API key rules and the MCP server are in test_monitor.py."""
import hashlib, hmac, http.server, json, pathlib, sys, tempfile, threading, time
sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import drone_alerts as a, events
n = 0
def ok(x, l):
    global n
    if not x: sys.exit("FAIL: " + l)
    n += 1
T = 1_800_000_000
def drone(i=1, t=T, **k): return {"id": f"SER{i}", "serial": f"SER{i}", "macs": [f"M{i}"], "last_seen": t, "track": [[t, 40.425028, -105.64538, 10.0]], "operator": [40.425052, -105.645387], "operator_seen": t, "operator_is_takeoff": False, **k}
with tempfile.TemporaryDirectory() as tmp:
    path = tmp + "/e.sqlite"; log = events.EventLog(path)
    ok(log.read() == {"events": [], "cursor": 0, "more": False, "reset": False}, "empty feed")
    log.watch_drones([drone(operator=None, operator_seen=0)], T); ok(not log.read()["events"], "waits a moment for positions"); log.watch_drones([drone(operator=None, operator_seen=0)], T + 20)
    log = events.EventLog(path); log.watch_drones([drone(t=T + 30)], T + 30); log.watch_drones([drone(t=T + 35)], T + 35)
    r = log.read(0); ok([e["type"] for e in r["events"]] == ["drone.detected", "drone.operator_located"] and r["cursor"] == 2, "one event per flight and one for the operator, also after a restart")
    d0, d1 = (e["data"] for e in r["events"]); ok(d0["operator_position"] is None and d1["operator_position"] == {"lat": 40.425052, "lon": -105.645387, "is_takeoff_point": False} and d1["position"] == {"lat": 40.425028, "lon": -105.64538, "height_m": 10.0, "time": T + 30} and d1["serial"] == "SER1", "event details")
    log.add("device.loitering_device", {"mac": "AA"}); ok([e["id"] for e in log.read(0, ["device"])["events"]] == [3] and log.read(0, ["drone.detected"])["cursor"] == 3 and not log.read(0, ["dev"])["events"] and not log.read(0, ["x' or 1=1 --"])["events"], "filter by type or group")
    r = log.read(0, (), 2); ok(r["more"] and r["cursor"] == 2 and [e["id"] for e in log.read(r["cursor"], (), 2)["events"]] == [3], "pages lose nothing"); ok([e["id"] for e in log.read(None, (), 2)["events"]] == [2, 3], "newest events without a cursor")
    r = log.read(999); ok(r["reset"] and len(r["events"]) == 3, "a cursor from an older feed starts again")
    t = time.monotonic(); ok(not log.read(3, (), 5, 0.3)["events"] and 0.25 < time.monotonic() - t < 2, "gives up waiting in time")
    threading.Timer(0.2, log.add, ("drone.detected", {})).start(); t = time.monotonic(); r = log.read(3, ["drone"], 5, 20); ok(len(r["events"]) == 1 and time.monotonic() - t < 5 and log.waiting == 0, "an event ends the wait")
    log.waiting = events.MAX_WAITING; t = time.monotonic(); log.read(4, (), 5, 20); ok(time.monotonic() - t < 2, "too many waiting requests are answered at once"); log.waiting = 0
    log.watch_drones([drone(i, T + 9000) for i in range(10, 90)], T + 9000); types = [e["type"] for e in log.read(4, (), 500)["events"]]; ok(types.count("drone.detected") == events.BURST and types.count("drone.flood") == 1, "fake drones can't flood the feed")
    events.KEEP = 5; log.add("x", {}); ok(len(log.read(0, (), 500)["events"]) == 5, "old events are dropped")
# messages
GOT = []
class In(http.server.BaseHTTPRequestHandler):
    def log_message(self, *x): pass
    def do_POST(self): GOT.append((self.rfile.read(int(self.headers["Content-Length"])), self.headers)); self.send_response(204); self.end_headers()
srv = http.server.HTTPServer(("127.0.0.1", 0), In); threading.Thread(target=srv.serve_forever, daemon=True).start(); a.NOTIFY = f"http://127.0.0.1:{srv.server_port}/"
w = a.Alerts(a.notify); w.check([drone(name='"}, {"evil": "{event}')], T); ok(list(json.loads(GOT[-1][0])) == ["text"] and "X-CYT-Signature" not in GOT[-1][1], "plain messages as before")
a.BODY = '{"chat": 5, "parts": [{"content": "CYT: {text}"}], "event": "{event}"}'
w = a.Alerts(a.notify); w.check([drone(name='"}, {"evil": "{event}')], T); b = json.loads(GOT[-1][0])
ok(b["chat"] == 5 and b["parts"][0]["content"].startswith("CYT: 🛸 Drone detected") and set(b) == {"chat", "parts", "event"} and b["event"]["type"] == "drone.detected" and b["event"]["data"]["position"]["lat"] == 40.425028, "custom shape with the event, and hostile names stay text")
with tempfile.NamedTemporaryFile("w") as f:
    f.write("s3cret\n"); f.flush(); a.SECRET_FILE = f.name; w = a.Alerts(a.notify); w.check([drone()], T)
    ok(GOT[-1][1]["X-CYT-Signature"] == "sha256=" + hmac.new(b"s3cret", GOT[-1][0], hashlib.sha256).hexdigest(), "signature")
    w = a.Alerts(a.notify); w.check([drone()], T, True); w.check([], T + 60); ok(json.loads(GOT[-1][0])["event"]["type"] == "drone.quiet_summary", "quiet summary event")
print(f"agents: all {n} checks passed")
