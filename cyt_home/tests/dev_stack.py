"""Local test copy of the whole page: made-up CYT data, a fake Kismet with moving drones, plain map tiles, and the page on http://127.0.0.1:18090."""
import os, sys, json, time, math, threading, http.server, pathlib, struct, zlib
sys.dont_write_bytecode = True
here = pathlib.Path(__file__).resolve().parent; sys.path.insert(0, str(here.parent))
FULL = ["1", "6", "11", "36", "149"]; K = {"hop": FULL, "rate": 5}
raw = json.load(open(here / "test_drones.json")); base = raw[0]; T0 = time.time()
SPOTS = [(40.430, -105.610, 40.428, -105.613), (40.440, -105.625, 40.4385, -105.621), (40.435, -105.600, 40.4385, -105.621), (40.422, -105.618, 40.424, -105.606)]
def drone(i):
    d = json.loads(json.dumps(base)); la, lo, ola, olo = SPOTS[i]; now = time.time(); u = d["uav.device"]; r = u["uav.remoteid"]; ang = lambda t: (t - T0) * 6 + i * 80
    d["kismet.device.base.macaddr"] = f"60:60:1F:AA:00:0{i}"; d["kismet.device.base.last_time"] = int(now)
    sn = f"TESTDRONE000000{i}" if i else "<img src=x onerror=alert(1)>"; u["uav.serialnumber"] = r["uav.remoteid.serial_number"] = sn; r["uav.remoteid.operator_id"] = f"OP-{i}"
    r["uav.remoteid.direction"] = (360 - ang(now)) % 360; r["uav.remoteid.operator_location_type"] = i % 2
    u["uav.telemetry_history"] = [{"uav.telemetry.timestamp": t, "uav.telemetry.height": 50, "uav.telemetry.location": {"kismet.common.location.geopoint": [lo + .002 * math.cos(math.radians(ang(t))), la + .002 * math.sin(math.radians(ang(t)))]}} for t in [int(now) - k for k in range(30, -1, -1)]]
    u["uav.telemetry.app_location"]["kismet.common.location.geopoint"] = [olo, ola]; return d
def tile(rgb):
    part = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    row = lambda y: b"\0" + b"".join(bytes(v - 25 if x == 0 or y == 0 else v for v in rgb) for x in range(256))
    return b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", 256, 256, 8, 2, 0, 0, 0)) + part(b"IDAT", zlib.compress(b"".join(row(y) for y in range(256)))) + part(b"IEND", b"")
class Fake(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def out(self, o): b = json.dumps(o).encode(); self.send_response(200); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if self.path.startswith("/tiles/"):
            b = tile({"street": (225, 232, 220), "sat": (70, 95, 60)}.get(self.path.split("/")[2], (70, 95, 60))); self.send_response(200); self.send_header("Content-Type", "image/png"); self.send_header("Content-Length", str(len(b))); self.end_headers(); return self.wfile.write(b)
        self.out([{"kismet.datasource.running": 1, "kismet.datasource.name": "wifi", "kismet.datasource.channels": FULL, "kismet.datasource.uuid": "W", "kismet.datasource.hop_channels": K["hop"], "kismet.datasource.hop_rate": K["rate"]}])
    def do_POST(self):
        b = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if "set_channel" in self.path: K["hop"], K["rate"] = b["channels"], b["rate"]; return self.out({})
        self.out([drone(i) for i in range(4)] if K["hop"] != FULL else [])
k = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Fake); threading.Thread(target=k.serve_forever, daemon=True).start()
src = (here / "test_monitor.py").read_text().split("\nn = 0\n")[0]
g = {"__file__": str(here / "test_monitor.py"), "__name__": "dev"}; exec(src, g); d = g["make"]("live"); cfg = json.loads((d / "cfg.json").read_text())
cfg["kismet"]["url"] = f"http://127.0.0.1:{k.server_port}"; T = f"http://127.0.0.1:{k.server_port}/tiles/"
cfg["map"] = {"street_url": T + "street/{z}/{x}/{y}.png", "satellite_url": T + "sat/{z}/{x}/{y}.png", "labels_url": T + "labels/{z}/{x}/{y}.png", "start_lat": 40.43, "start_lon": -105.61, "start_zoom": 12}; (d / "cfg.json").write_text(json.dumps(cfg))
m = g["new"].CYTHomeMonitor(str(d / "cfg.json")); threading.Thread(target=m.run_daemon, args=(60,), daemon=True).start()
import sqlite3; os.environ["FAA_DB"] = str(d / "faa.sqlite"); q = sqlite3.connect(d / "faa.sqlite")
q.executescript("""create table serials(serial, make, model); create table ranges(lo, hi, make, model); create table prefixes(prefix, make, model); create table makers(code, make); create table owners(n, serial, name, place, government); create table meta(key primary key, value);
insert into serials values('TESTDRONE0000001','DJI','Mini 4 Pro'); insert into owners values('N1TEST','TESTDRONE0000003','CITY OF TEST','Test, CA',1); insert into meta values('updated',1797730879),('models',491),('registered',16611),('government',790);"""); q.commit(); q.close()
os.environ.update(CYT_URL="http://127.0.0.1:18088", KEY_FILE=str(d / ".cyt_admin_key"), PORT="18090"); import cyt_web
print("ready", flush=True); http.server.ThreadingHTTPServer(("127.0.0.1", 18090), cyt_web.Handler).serve_forever()
