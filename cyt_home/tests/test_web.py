"""The web server's access rules and map tiles, in both ways of running it."""
import http.client, http.server, json, os, pathlib, subprocess, sys, tempfile, threading
sys.dont_write_bytecode = True
home = pathlib.Path(__file__).resolve().parent.parent; sys.path.insert(0, str(home))
n = 0
def ok(x, label):
    global n
    if not x: sys.exit(f"FAIL: {label}")
    n += 1
SEEN, MAP = [], {}
class Cyt(http.server.BaseHTTPRequestHandler):
    """Stands in for the CYT service and for a map server."""
    def log_message(self, *a): pass
    def out(self, status, kind, b): self.send_response(status); self.send_header("Content-Type", kind); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if self.path.startswith("/t/"): return self.out(200, "image/png", self.path.encode())
        if self.path.startswith("/html/"): return self.out(200, "text/html", b"<script>")
        SEEN.append((self.path, self.headers["X-API-Key"])); self.out(200, "application/json", json.dumps({"map": MAP, "drones": []}).encode())
    def do_POST(self): SEEN.append((self.path, self.rfile.read(int(self.headers["Content-Length"])))); self.out(200, "application/json", b"{}")
up = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Cyt); threading.Thread(target=up.serve_forever, daemon=True).start(); U = f"http://127.0.0.1:{up.server_port}"
MAP.update(street_url=U + "/t/{z}/{x}/{y}?key=SECRET", satellite_url=U + "/html/{z}/{x}/{y}", labels_url="", street_attribution="me", start_lat=1, start_lon=2, start_zoom=3)
key = tempfile.NamedTemporaryFile("w"); key.write("thekey"); key.flush()
os.environ.update(CYT_URL=U, KEY_FILE=key.name, FAA_DB="/nonexistent"); import cyt_web as w
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), w.Handler); threading.Thread(target=srv.serve_forever, daemon=True).start(); port = srv.server_port
w.LOCAL_HOSTS = {f"127.0.0.1:{port}", f"localhost:{port}"}
def call(path, body=None, **h):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10); c.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), {k.replace("_", "-"): v for k, v in h.items()})
    r = c.getresponse(); return r.status, r.read(), r.headers
good = {"Origin": f"http://127.0.0.1:{port}", "X_CYT": "1", "Content_Type": "application/json"}
# on this computer only
ok(call("/")[0] == 200 and b"Sign out" not in call("/")[1] and "script-src 'self'" in call("/")[2]["Content-Security-Policy"], "local page")
ok(call("/", Host="evil.example")[0] == 403 and call("/api/admin/config", Host=f"evil.example:{port}")[0] == 403, "another name for this address is refused")
ok(call("/api/status")[0] == 200 and SEEN[-1] == ("/api/status", "thekey"), "key is added")
ok(call("/api/admin/secret")[0] == 404 and call("/../cyt_web.py")[0] == 404 and call("/.cyt_admin_key")[0] == 404, "only listed paths")
ok(call("/api/admin/scan", {}, **good)[0] == 200, "allowed change")
for miss in ({"Origin": "http://evil.example"}, {"X_CYT": "0"}, {"Content_Type": "text/plain"}): ok(call("/api/admin/scan", {}, **{**good, **miss})[0] == 403, f"refused change {miss}")
# map
s, b, h = call("/tile/street/3/1/2"); ok(s == 200 and b == b"/t/3/1/2?key=SECRET" and h["Content-Type"] == "image/png" and "max-age=604800" in h["Cache-Control"], "tile")
ok(call("/tile/satellite/3/1/2")[0] == 404 and call("/tile/labels/3/1/2")[0] == 404 and call("/tile/x/3/1/2")[0] == 404, "only pictures, only known layers")
info = call("/api/map")[1]; ok(b"SECRET" not in info and b"127.0.0.1" not in info and json.loads(info)["satellite"] is True and json.loads(info)["labels"] is False, "map addresses stay private")
v = json.loads(info)["version"]; MAP["street_url"] = U + "/t/new/{z}/{x}/{y}"; call("/api/admin/config", {"map": {}}, **good); ok(json.loads(call("/api/map")[1])["version"] != v and call("/tile/street/3/1/2")[1] == b"/t/new/3/1/2", "a new map source is used at once")
t = lambda u: call("/api/map/test", {"url": u, "z": 1, "x": 0, "y": 0}, **good)
ok(t(U + "/t/{z}/{x}/{y}")[0] == 200 and t(U + "/html/{z}/{x}/{y}")[0] == 400 and t("http://127.0.0.1:1/{z}/{x}/{y}")[0] == 400 and t("file:///etc/{z}/{x}/{y}")[0] == 400 and call("/api/map/test", {"url": 5}, **good)[0] == 400, "map test")
# behind a sign-in proxy
w.TRUSTED, w.USERS, w.ORIGIN, w.SIGN_OUT = "127.0.0.1", {"ann"}, "https://cyt.example", '/out"><b>'
ok(call("/")[0] == 403 and call("/", X_authentik_username="bob")[0] == 403 and b"&quot;&gt;&lt;b&gt;" in call("/", X_authentik_username="ann", Host="cyt.example")[1], "only listed users")
ok(call("/api/admin/scan", {}, **{**good, "X_authentik_username": "ann"})[0] == 403 and call("/api/admin/scan", {}, **{**good, "Origin": "https://cyt.example", "X_authentik_username": "ann"})[0] == 200, "changes need the site's own origin")
w.TRUSTED = "10.0.0.9"; ok(call("/", X_authentik_username="ann")[0] == 403, "only the proxy's address")
run = lambda **e: subprocess.run([sys.executable, "-B", str(home / "cyt_web.py")], env={**os.environ, **e}, capture_output=True, text=True, timeout=20)
ok("127.0.0.1" in run(BIND_ADDR="0.0.0.0").stderr and "ALLOWED_USERS" in run(TRUSTED_PEER="10.0.0.9").stderr, "refuses an open address without a sign-in proxy")
print(f"web: all {n} checks passed")
