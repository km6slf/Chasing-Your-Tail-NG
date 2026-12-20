"""CYT web page. Serves static/, passes an allowlist of calls to the CYT service, and fetches map tiles.

Two ways to run it:
- On this computer only (default): http://127.0.0.1:8766, no sign-in. It refuses to listen on any other address.
- Behind a sign-in proxy: set TRUSTED_PEER (the proxy's address), ALLOWED_USERS and ORIGIN. Requests are accepted only
  from that address and only with one of those names in LOGIN_HEADER, which the proxy must set itself.
"""
import html
import http.server
import ipaddress
import json
import os
import pathlib
import re
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib

import faa

HERE = pathlib.Path(__file__).parent
CYT = os.environ.get("CYT_URL", "http://127.0.0.1:8088")
BIND = os.environ.get("BIND_ADDR", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8766"))
TRUSTED = os.environ.get("TRUSTED_PEER", "")
USERS = {u for u in os.environ.get("ALLOWED_USERS", "").split(",") if u}
LOGIN_HEADER = os.environ.get("LOGIN_HEADER", "X-authentik-username")
ORIGIN = os.environ.get("ORIGIN", "")
SIGN_OUT = os.environ.get("SIGN_OUT_URL", "")
KEY_FILE = pathlib.Path(os.environ.get("KEY_FILE", str(HERE / ".cyt_admin_key")))
LOCAL_HOSTS = {f"{h}:{PORT}" for h in ("127.0.0.1", "localhost", "[::1]")}
STATIC = HERE / "static"
JS, CSS = "text/javascript; charset=utf-8", "text/css; charset=utf-8"
FILES = {"/app.js": ("app.js", JS), "/map.js": ("map.js", JS), "/lib/leaflet.js": ("lib/leaflet.js", JS), "/lib/leaflet.css": ("lib/leaflet.css", CSS),
         "/style.css": ("style.css", CSS), "/icon.svg": ("icon.svg", "image/svg+xml")}
GET = {"status", "alerts", "devices", "adsb", "probes", "returning", "admin/config", "admin/system", "admin/log", "admin/drones"}
POST = {"whitelist/mac", "whitelist/ssid", "baseline/classify", "admin/whitelist/ssid/remove", "admin/device/reset",
        "admin/config", "admin/scan", "admin/learn", "admin/learn/undo", "admin/kismet/test",
        "admin/drones/mode", "admin/drones/clear", "admin/drones/name"}
TILE_RE = re.compile(r"/tile/(street|satellite|labels)/(\d{1,2})/(\d{1,7})/(\d{1,7})")
MAX_TILE = 5 * 1024 * 1024
CSP = "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"


class Problem(Exception):
    """A message for the person using the page."""


def cyt(path, data=None):
    """Call the CYT service. Returns (status, body)."""
    try:
        key = KEY_FILE.read_text().strip()
    except OSError:
        return 502, json.dumps({"message": f"The API key file {KEY_FILE} can't be read. Start the CYT service first"}).encode()
    req = urllib.request.Request(CYT + path, data=data, headers={"X-API-Key": key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return (502 if e.code == 401 else e.code), e.read()  # a key problem is ours, not the visitor's sign-in
    except (OSError, ValueError):
        return 502, b'{"message": "The CYT service is not answering"}'


class MapSettings:
    """The "map" settings, kept for 30 seconds so each tile doesn't ask for them again."""
    def __init__(self):
        self.lock, self.value, self.at = threading.Lock(), None, 0

    def get(self):
        with self.lock:
            if self.value is None or time.monotonic() - self.at > 30:
                status, body = cyt("/api/admin/config")
                if status != 200:
                    raise Problem(json.loads(body).get("message", "The CYT service is not answering"))
                self.value, self.at = json.loads(body)["map"], time.monotonic()
            return self.value

    def forget(self):
        with self.lock:
            self.value = None


MAP = MapSettings()


def fetch_tile(template, z, x, y):
    """(type, bytes) of one map picture. Only pictures are passed on, whatever the address points to."""
    url = template.replace("{z}", str(z)).replace("{x}", str(x)).replace("{y}", str(y))
    req = urllib.request.Request(url, headers={"User-Agent": "CYT-Home/1.0 (self-hosted radio map)"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            kind, body = r.headers.get_content_type(), r.read(MAX_TILE + 1)
    except urllib.error.HTTPError as e:
        raise Problem("There is no tile for this spot (error 404)" if e.code == 404 else f"The map server answered with error {e.code}")
    except (OSError, ValueError) as e:
        raise Problem(f"The map server is not answering ({getattr(e, 'reason', None) or e})")
    if kind not in ("image/png", "image/jpeg", "image/webp", "image/gif", "image/avif") or len(body) > MAX_TILE:
        raise Problem(f"That address sent {kind}, not a map picture")
    return kind, body


class Handler(http.server.BaseHTTPRequestHandler):
    server_version, sys_version, timeout = "cyt-web", "", 30

    def log_message(self, fmt, *args):
        if self.command == "POST":
            print(self.headers.get(LOGIN_HEADER, "-") if TRUSTED else "local", fmt % args, flush=True)

    def out(self, status, body, kind="application/json", cache="no-store"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        self.send_response(status)
        for k, v in (("Content-Type", kind), ("Content-Length", str(len(body))), ("Cache-Control", cache),
                     ("Content-Security-Policy", CSP), ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer")):
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def allowed(self):
        if TRUSTED:
            good = self.client_address[0] == TRUSTED and self.headers.get(LOGIN_HEADER) in USERS
        else:  # another website's name pointing at 127.0.0.1 must not work either
            good = ipaddress.ip_address(self.client_address[0]).is_loopback and self.headers.get("Host") in LOCAL_HOSTS
        if not good:
            self.out(403, {"message": "Sign in first"})
        return good

    def forward(self, path, data=None):
        status, body = cyt(path, data)
        if status == 200 and path.split("?")[0] == "/api/admin/drones":
            body = faa.enrich(json.loads(body))
        self.out(status, body)

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        if url.path == "/healthz":
            return self.out(200, {"ok": True})
        if not self.allowed():
            return
        if url.path == "/":
            link = f'<a class="out" href="{html.escape(SIGN_OUT)}">Sign out</a>' if SIGN_OUT else ""
            page = (STATIC / "index.html").read_text(encoding="utf-8").replace("<!--SIGN_OUT-->", link)
            return self.out(200, page.encode(), "text/html; charset=utf-8")
        if url.path in FILES:
            name, kind = FILES[url.path]
            return self.out(200, (STATIC / name).read_bytes(), kind)
        tile = TILE_RE.fullmatch(url.path)
        if tile:
            return self.tile(*tile.groups())
        if url.path == "/api/map":
            return self.map_info()
        if url.path.startswith("/api/") and url.path[5:] in GET:
            return self.forward(url.path + ("?" + url.query if url.query else ""))
        self.out(404, {"message": "Not found"})

    do_HEAD = do_GET

    def map_info(self):
        """What the map needs to draw. Tile addresses stay on the server, because they can contain an access key."""
        try:
            m = MAP.get()
        except Problem as e:
            return self.out(502, {"message": str(e)})
        info = {k: v for k, v in m.items() if not k.endswith("_url")}
        info["satellite"], info["labels"] = bool(m["satellite_url"]), bool(m["labels_url"])
        info["version"] = zlib.crc32("\n".join(m[k] for k in ("street_url", "satellite_url", "labels_url")).encode())  # new source, new browser cache
        self.out(200, info)

    def tile(self, layer, z, x, y):
        try:
            template = MAP.get()[layer + "_url"]
            if not template:
                return self.out(404, b"", "text/plain")
            kind, body = fetch_tile(template, int(z), int(x), int(y))
        except Problem:
            return self.out(404, b"", "text/plain", "private, max-age=600")
        self.out(200, body, kind, "private, max-age=604800")

    def test_map(self, body):
        try:
            b = json.loads(body)
            z, x, y = (b[k] for k in ("z", "x", "y"))
            url = b["url"]
            if not all(type(v) is int and 0 <= v < 2 ** 22 for v in (z, x, y)) or not isinstance(url, str) or len(url) > 500:
                raise ValueError
        except (ValueError, KeyError, TypeError):
            return self.out(400, {"message": "Bad request"})
        if not re.match(r"https?://", url) or not all(p in url for p in ("{z}", "{x}", "{y}")):
            return self.out(400, {"message": "The address must start with http:// or https:// and contain {z}, {x} and {y}"})
        try:
            fetch_tile(url, z, x, y)
        except Problem as e:
            return self.out(400, {"message": str(e)})
        self.out(200, {"message": "Works. The map server sent a picture"})

    def do_POST(self):
        if not self.allowed():
            return
        # another website must not be able to change settings through a signed-in browser
        origin = ORIGIN if TRUSTED else "http://" + self.headers.get("Host", "")
        if self.headers.get("Origin") != origin or self.headers.get("X-CYT") != "1" or self.headers.get_content_type() != "application/json":
            return self.out(403, {"message": "Request refused"})
        path = urllib.parse.urlsplit(self.path).path
        try:
            size = int(self.headers.get("Content-Length", 0))
        except ValueError:
            size = 0
        if not 0 < size <= 65536:
            return self.out(400, {"message": "Bad request size"})
        body = self.rfile.read(size)
        if path == "/api/map/test":
            return self.test_map(body)
        if not path.startswith("/api/") or path[5:] not in POST:
            return self.out(404, {"message": "Not found"})
        if path == "/api/admin/config":
            MAP.forget()
        self.forward(path, body)
        if path == "/api/admin/config":
            MAP.forget()


def main():
    if TRUSTED and not (USERS and ORIGIN):
        sys.exit("TRUSTED_PEER also needs ALLOWED_USERS and ORIGIN")
    if not TRUSTED and BIND not in ("127.0.0.1", "::1", "localhost"):
        sys.exit("Without a sign-in proxy (TRUSTED_PEER) the page only runs on 127.0.0.1. See docs/HOME_STATION.md")
    http.server.ThreadingHTTPServer.daemon_threads = True
    print(f"CYT page on http://{BIND}:{PORT}", flush=True)
    http.server.ThreadingHTTPServer((BIND, PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
