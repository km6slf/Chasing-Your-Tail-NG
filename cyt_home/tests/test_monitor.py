"""Runs the patched service against made-up Kismet data. usage: python3 test_monitor.py"""
import os
import base64, http.server, importlib.util, json, pathlib, shutil, sqlite3, sys, tempfile, threading, time, urllib.request, urllib.error
sys.dont_write_bytecode = True
here = pathlib.Path(__file__).parent
sys.path.insert(0, str(here.parent))
def load(fn, name):
    from importlib.machinery import SourceFileLoader
    spec = importlib.util.spec_from_loader(name, SourceFileLoader(name, str(here.parent / fn)))
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m
new = load("cyt_home_monitor.py", "cyt_new")
tmp = pathlib.Path(tempfile.mkdtemp(prefix="cyt-test-"))
now = int(time.time())
DEV = [  # mac, phy, type, first, last, signal, manuf, adv, probed
    ("AA:00:00:00:00:01", "IEEE802.11", "Wi-Fi Client", now-1200, now-5, -40, "Near", [], []),
    ("AA:00:00:00:00:02", "IEEE802.11", "Wi-Fi Client", now-30, now-9, -80, "Hunter", [], ["HomeNet", "<img src=x>"]),
    ("AA:00:00:00:00:03", "IEEE802.11", "Wi-Fi AP", now-99999, now-3, -70, "Router", ["CoolAP"], []),
    ("AA:00:00:00:00:04", "IEEE802.11", "Wi-Fi Client", now-20000, now-4, -75, "Fridge", [], ["CafeWiFi"]),
    ("AA:00:00:00:00:05", "ADSB", "Airplane", now-60, now-2, 0, "ADSB", [], []),
    ("AA:00:00:00:00:06", "IEEE802.11", "Wi-Fi Client", now-90000, now-80000, -60, "Old", [], ["CafeWiFi"]),
]
def make(name):
    d = tmp / name; (d / "store").mkdir(parents=True)
    db = sqlite3.connect(d / "a.kismet")
    db.execute("create table devices(devmac,phyname,type,first_time int,last_time int,strongest_signal int,bytes_data int,device)")
    for m, phy, t, f, l, sig, man, adv, pr in DEV:
        blob = {"kismet.device.base.manuf": man, "kismet.device.base.commonname": man, "pad": "x"*9000, "dot11.device": {
            "dot11.device.advertised_ssid_map": [{"dot11.advertisedssid.ssid": x} for x in adv],
            "dot11.device.probed_ssid_map": [{"dot11.probedssid.ssid": x} for x in pr]}}
        db.execute("insert into devices values(?,?,?,?,?,?,?,?)", (m, phy, t, f, l, sig, 0, json.dumps(blob)))
    db.commit(); db.close()
    cfg = {"kismet_db_path": str(d / "*.kismet"), "storage_dir": str(d / "store"), "api": {"enabled": True, "port": 18088, "require_key": False}, "kismet_log_dir": str(d),
           "kismet": {"url": "http://127.0.0.1:1", "auth": "password", "username": "u", "password": "k1smet"},  # never a real Kismet
           "thresholds": {"loitering_minutes": 10, "high_proximity_rssi_dbm": -50, "night_watch_start_hour": 23, "night_watch_end_hour": 6, "auto_baseline_hours_threshold": 4},
           "whitelist": {"household_macs": [], "home_ssids": ["HomeNet"]},
           "mqtt": {"enabled": False, "broker": "192.0.2.1", "port": 1883, "username": "", "password": "hunter2", "discovery_prefix": "homeassistant", "topic_prefix": "cyt_home"}}
    (d / "cfg.json").write_text(json.dumps(cfg)); return d
n = 0
def save_refused(call, url, key): return "Turn off drone detection" in call("/api/admin/config", {"kismet": {"url": url, "password": "k1smet"}}, key)[1]["message"]
def ok(cond, label):
    global n
    if not cond: sys.exit(f"FAIL: {label}")
    n += 1
try:
    # 1. one scan of Kismet's files
    d = make("files"); m = new.CYTHomeMonitor(str(d / "cfg.json")); m.execute_scan(0, False)
    al = [json.loads(x) for x in (d / "store/alerts.jsonl").read_text().splitlines()]
    from_files = (sorted((a["alert_type"], a["mac"], a["duration_minutes"]) for a in al if a["alert_type"] != "NIGHT_WATCH_ACTIVITY"), {k: {f: v[f] for f in ("classification", "manuf", "adv_ssids", "probed_ssids", "strongest_signal")} for k, v in m.baseline.items()})
    ok({a[0] for a in from_files[0]} >= {"LOITERING_DEVICE", "HIGH_PROXIMITY", "PROBE_HUNTING"}, "alert rules fire")
    ok({k[-2:]: v["classification"] for k, v in from_files[1].items()} == {"01": "unknown", "02": "unknown", "03": "stationary_ap", "04": "stationary_baseline", "05": "adsb_aircraft", "06": "unknown"}, "classes")
    # the same devices read over Kismet's web API give the same result
    KIS = {"auth": [], "paths": [], "redirect": ""}
    class Kis(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            KIS["auth"].append(self.headers["Authorization"] or self.headers["Cookie"]); KIS["paths"].append(self.path)
            if KIS["redirect"]: self.send_response(302); self.send_header("Location", KIS["redirect"]); self.end_headers(); return
            good = KIS["auth"][-1] in ("Basic " + base64.b64encode(b"u:k1smet").decode(), "KISMET=T0KEN")
            since = int(self.path.split("/")[3]) if "last-time" in self.path else 0
            out = [{"kismet.datasource.running": 1, "kismet.datasource.name": "wifi0"}] if "sources" in self.path else [{"junk": 1}] + [
                {"kismet.device.base.macaddr": mac, "kismet.device.base.phyname": phy, "kismet.device.base.type": t, "kismet.device.base.first_time": f, "kismet.device.base.last_time": l,
                 "kismet.device.base.signal": {"kismet.common.signal.max_signal": sig} if sig else 0, "kismet.device.base.datasize": 0, "kismet.device.base.manuf": man, "kismet.device.base.commonname": man,
                 "dot11.device": {"dot11.device.advertised_ssid_map": [{"dot11.advertisedssid.ssid": x} for x in adv], "dot11.device.probed_ssid_map": [{"dot11.probedssid.ssid": x} for x in pr]}} for mac, phy, t, f, l, sig, man, adv, pr in DEV if l >= since]
            b = json.dumps(out).encode() if good else b"{}"; self.send_response(200 if good else 401); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    kis = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Kis); threading.Thread(target=kis.serve_forever, daemon=True).start(); KURL = f"http://127.0.0.1:{kis.server_port}"
    d = make("api"); cfg = json.loads((d / "cfg.json").read_text()); cfg["kismet"].update(url=KURL, read_from="api"); cfg["kismet_db_path"] = "/nonexistent/*.kismet"; (d / "cfg.json").write_text(json.dumps(cfg))
    m = new.CYTHomeMonitor(str(d / "cfg.json")); m.execute_scan(0, False); al = [json.loads(x) for x in (d / "store/alerts.jsonl").read_text().splitlines()]
    ok((sorted((a["alert_type"], a["mac"], a["duration_minutes"]) for a in al if a["alert_type"] != "NIGHT_WATCH_ACTIVITY"), {k: {f: v[f] for f in ("classification", "manuf", "adv_ssids", "probed_ssids", "strongest_signal")} for k, v in m.baseline.items()}) == from_files, "reading over the API equals reading the files")
    m.execute_scan(600, True); ok(KIS["paths"][-1].split("/")[3].isdigit() and abs(int(KIS["paths"][-1].split("/")[3]) - (time.time() - 600)) < 5, "asks only for recent devices")
    # first start without any settings
    e = tmp / "first"; e.mkdir(); m0 = new.CYTHomeMonitor(str(e / "c.json"))
    ok((e / "c.json").stat().st_mode & 0o777 == 0o600 and (e / ".cyt_admin_key").stat().st_mode & 0o777 == 0o600 and len(m0.admin_key()) > 30 and m0.api_bind == "127.0.0.1" and m0.require_key, "safe defaults on first start")
    m1 = new.CYTHomeMonitor(str(e / "c.json")); ok(m1.admin_key() == m0.admin_key(), "key is kept")

    # 2. the running daemon and its API
    d = make("live"); (d / ".cyt_admin_key").write_text("k" * 40)
    m = new.CYTHomeMonitor(str(d / "cfg.json")); threading.Thread(target=m.run_daemon, args=(60,), daemon=True).start()
    def call(path, body=None, key=None):
        req = urllib.request.Request("http://127.0.0.1:18088" + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json", **({"X-API-Key": key} if key else {})})
        try:
            with urllib.request.urlopen(req, timeout=10) as r: return r.status, json.load(r)
        except urllib.error.HTTPError as e: return e.code, json.load(e)
    K = "k" * 40
    def until(f, label):
        end = time.time() + 15
        while time.time() < end:
            try:
                if f(): return ok(True, label)
            except (OSError, KeyError): pass
            time.sleep(.05)
        sys.exit(f"FAIL (timeout): {label}")
    until(lambda: call("/api/alerts")[1]["count"] >= 3, "daemon scans and alerts")
    for p in ("config", "system", "log"):
        ok(call(f"/api/admin/{p}")[0] == 401 and call(f"/api/admin/{p}", key="wrong")[0] == 401, f"{p} needs the key")
        ok(call(f"/api/admin/{p}", key=K)[0] == 200, f"{p} works with the key")
    ok(call("/api/admin/drones")[0] == 401 and call("/api/admin/drones/mode", {"enabled": True})[0] == 401, "drone API needs the key")
    ok(call("/api/admin/drones?hours=1", key=K)[1]["drones"] == [], "drone list")
    ok(all(call("/api/admin/drones/mode", x, K)[0] == 400 for x in ({}, {"enabled": 1}, {"enabled": True, "hours": -1}, {"enabled": True, "hours": True})), "bad drone modes")
    ok(call("/api/admin/drones/name", {"id": "S1", "name": "x"})[0] == 401 and call("/api/admin/drones/name", {"id": "S1", "name": " My\n  drone "}, K)[0] == 200 and call("/api/admin/drones", key=K)[1]["names"] == {"S1": "My drone"}, "name a drone")
    ok(all(call("/api/admin/drones/name", x, K)[0] == 400 for x in ({}, {"id": "", "name": "x"}, {"id": 5, "name": "x"})) and call("/api/admin/drones/name", {"id": "S1", "name": ""}, K)[0] == 200 and call("/api/admin/drones", key=K)[1]["names"] == {}, "bad names, remove name")
    ok(call("/api/admin/drones/mode", {"enabled": True}, K)[0] == 503, "drone mode without Kismet says so")
    ok(call("/api/admin/config", {"drone": {"keep_days": 3, "hop_rate": 2}}, K)[0] == 200 and m.config["drone"] == {"keep_days": 3, "hop_rate": 2.0}, "drone settings")
    ok(all(call("/api/admin/config", {"drone": x}, K)[0] == 400 for x in ({"channels": []}, {"channels": "6"}, {"keep_days": 0}, {"x": 1}, {"quiet_enabled": 1}, {"quiet_start_hour": 24}, {"quiet_end_hour": 7.5}, {"quiet_enabled": True, "quiet_start_hour": 7, "quiet_end_hour": 7})), "bad drone settings")
    ok(call("/api/admin/drones", key=K)[1]["quiet"] is False and not any(m.quiet_now(h) for h in range(24)), "quiet hours are off by default")
    q = lambda a, b: call("/api/admin/config", {"drone": {"quiet_enabled": True, "quiet_start_hour": a, "quiet_end_hour": b}}, K)[0] == 200 and [h for h in range(24) if m.quiet_now(h)]
    ok(q(22, 7) == [0, 1, 2, 3, 4, 5, 6, 22, 23] and q(1, 5) == [1, 2, 3, 4] and q(22, 0) == [22, 23], "quiet hours across midnight and within a day")
    h = new.datetime.now(m.tz).hour; q(h, (h + 2) % 24); ok(call("/api/admin/drones", key=K)[1]["quiet"] is True, "the alerter is told when it is quiet"); call("/api/admin/config", {"drone": {"quiet_enabled": False}}, K)
    for p in ("config", "scan", "learn", "learn/undo", "device/reset", "whitelist/ssid/remove"):
        ok(call(f"/api/admin/{p}", {"x": 1})[0] == 401, f"POST {p} needs the key")
    c = call("/api/admin/config", key=K)[1]
    ok("hunter2" not in json.dumps(c) and c["mqtt"]["password_set"], "MQTT password is hidden")
    devs = call("/api/devices?limit=3")[1]
    seen = [x["last_seen"] for x in devs["devices"]]
    ok(devs["total"] == 6 and devs["count"] == 3 and seen == sorted(seen, reverse=True), "newest first")
    ok(call("/api/devices?sort=signal")[1]["devices"][0]["strongest_signal"] == -40 and call("/api/devices?sort=signal")[1]["devices"][-1]["strongest_signal"] == 0, "signal sort")
    ok(call("/api/devices?q=fridge")[1]["total"] == 1 and call("/api/devices?sort=zz")[0] == 400 and call("/api/devices?limit=x")[0] == 400, "search and bad input")
    ok(call("/api/devices?aircraft=0")[1]["total"] == 5, "hide aircraft")
    ok(all(a["alert_type"] == "PROBE_HUNTING" for a in call("/api/alerts?type=probe_hunting")[1]["alerts"]), "alert filter")
    pr = call("/api/probes?days=1")[1]["probes"]
    ok(pr[0]["ssid"] == "CafeWiFi" or len(pr) == 3, "probe names"); ok(any(x["is_home"] for x in pr), "home flag")
    ok(call("/api/adsb")[1]["count"] == 1 and call("/api/status")[1]["total_devices_tracked"] == 6, "old endpoints")
    # whitelist + undo, ignored, manual classes stick
    A, F = "AA:00:00:00:00:01", "AA:00:00:00:00:04"
    ok(call("/api/whitelist/mac", {"mac": "zz"})[0] == 400 and call("/api/whitelist/mac", {"mac": 5})[0] == 400, "bad MAC")
    ok(call("/api/whitelist/mac", {"mac": A, "note": "mine"})[0] == 200 and m.baseline[A]["classification"] == "household_whitelisted", "whitelist")
    ok(call("/api/admin/device/reset", {"mac": A}, K)[1]["device"]["classification"] == "unknown", "whitelist undo")
    ok(json.loads((d / "cfg.json").read_text())["whitelist"]["household_macs"] == [], "undo saved")
    ok(call("/api/baseline/classify", {"mac": F, "classification": "unknown"})[0] == 200, "classify")
    m.execute_scan(0, False); ok(m.baseline[F]["classification"] == "unknown", "manual class survives a scan")
    call("/api/baseline/classify", {"mac": A, "classification": "ignored"}); m.recent_alert_cooldowns.clear()
    ok(m.evaluate_threats({"mac": A, "first_time": now-1200, "last_time": now, "strongest_signal": -40, "manuf": "", "type": "", "probed_ssids": ["HomeNet"], "is_randomized": False}) == [], "ignored devices do not alert")
    ok(call("/api/admin/device/reset", {"mac": F}, K)[1]["device"]["classification"] == "stationary_baseline", "reset returns to automatic")
    ok(call("/api/whitelist/ssid", {"ssid": "Guest"})[0] == 200 and call("/api/admin/whitelist/ssid/remove", {"ssid": "Guest"}, K)[0] == 200 and "Guest" not in m.home_ssids, "network add/remove")
    # settings
    good = {"thresholds": {"loitering_minutes": 15, "auto_baseline_hours_threshold": 6.5}, "scan_interval_seconds": 45, "timezone": "America/Chicago", "verbose_logging": True, "mqtt": {"topic_prefix": "cyt/x"}}
    ok(call("/api/admin/config", good, K)[0] == 200 and m.loitering_seconds == 900 and m.interval() == 45 and str(m.tz) == "America/Chicago", "settings apply live")
    saved = json.loads((d / "cfg.json").read_text())
    ok(saved["mqtt"]["password"] == "hunter2" and saved["mqtt"]["topic_prefix"] == "cyt/x" and saved["thresholds"]["high_proximity_rssi_dbm"] == -50, "settings saved, rest kept")
    before = (d / "cfg.json").read_text()
    for bad in ({"thresholds": {"loitering_minutes": 0}}, {"thresholds": {"nope": 1}}, {"thresholds": {"loitering_minutes": True}}, {"thresholds": {"auto_baseline_hours_threshold": float("nan")}},
                {"thresholds": {"loitering_minutes": 700}}, {"scan_interval_seconds": 5}, {"timezone": "../../etc/passwd"}, {"timezone": "Mars/Base"}, {"kismet_db_path": "/etc/passwd"},
                {"kismet_db_path": "/var/log/kismet/../../etc/x.kismet"}, {"storage_dir": "/tmp"}, {"kismet_log_dir": "/etc"}, {"api": {"port": 1}}, {"whitelist": {}}, {"mqtt": {"broker": "a b"}}, {"mqtt": {"port": 99999}}, {"mqtt": []},
                {"scan_interval_seconds": 50, "timezone": 5}):
        ok(call("/api/admin/config", bad, K)[0] == 400, f"rejects {bad}")
    ok((d / "cfg.json").read_text() == before and m.interval() == 45, "rejected settings change nothing")
    # Kismet connection
    ok(m.drones.mode["enabled"] and save_refused(call, KURL, K), "address is locked while drone detection is on"); call("/api/admin/drones/mode", {"enabled": False}, K)
    test = lambda b: call("/api/admin/kismet/test", b, K); save = lambda b: call("/api/admin/config", {"kismet": b}, K)
    ok("k1smet" not in json.dumps(call("/api/admin/config", key=K)[1]) and call("/api/admin/config", key=K)[1]["kismet"]["password_set"], "Kismet password is hidden")
    seen = len(KIS["auth"]); s_, r_ = test({"url": KURL}); ok(s_ == 400 and "again" in r_["message"] and save({"url": KURL})[0] == 400 and len(KIS["auth"]) == seen, "a saved password is never sent to a new address")
    s_, r_ = test({"url": KURL, "password": "wrong"}); ok(s_ == 400 and "refused" in r_["message"], "wrong password is explained")
    s_, r_ = test({"url": KURL + "/", "password": "k1smet"}); ok(s_ == 200 and "wifi0" in r_["message"] and m.kismet.url == "http://127.0.0.1:1", "test works and saves nothing")
    KIS["redirect"] = "http://127.0.0.1:1/"; ok(test({"url": KURL, "password": "k1smet"})[0] == 400, "redirects are not followed"); KIS["redirect"] = ""
    ok(save({"url": KURL, "auth": "token", "api_key": "T0KEN"})[0] == 200 and m.kismet.request("/datasource/all_sources.json") and KIS["auth"][-1] == "KISMET=T0KEN" and "password" not in m.config["kismet"], "token login replaces the password")
    ok(save({"url": "http://192.0.2.9:2501", "auth": "auto"})[0] == 400, "automatic login stays on this computer")
    for bad in ({"url": "ftp://x"}, {"url": "http://u:p@x"}, {"url": "http://x y"}, {"url": "http://x:99999"}, {"url": 5}, {"auth": "none"}, {"read_from": "db"}, {"api_key": "a\r\nb"}, {"zz": 1}, {"auth": "password", "username": "", "password": "x"}, []):
        ok(save(bad)[0] == 400, f"rejects Kismet {bad}")
    # map
    good = {"street_url": "http://maps.example:8080/a/{z}/{x}/{y}.png?key=abc", "satellite_url": "", "start_lat": 10.5, "start_lon": -20, "start_zoom": 9}
    ok(call("/api/admin/config", {"map": good}, K)[0] == 200 and {**call("/api/admin/config", key=K)[1]["map"]}.items() >= good.items(), "map settings")
    for bad in ({"street_url": ""}, {"street_url": "https://x/{z}/{x}.png"}, {"street_url": "https://{s}.x/{z}/{x}/{y}.png"}, {"street_url": "file:///etc/{z}{x}{y}"}, {"labels_url": "https://x/{z}/{x}/{y} "}, {"start_lat": 91}, {"start_zoom": 2.5}, {"street_attribution": 5}, {"q": 1}):
        ok(call("/api/admin/config", {"map": bad}, K)[0] == 400, f"rejects map {bad}")
    m.require_key = True; ok(call("/api/status")[0] == 401 and call("/api/whitelist/ssid", {"ssid": "x"})[0] == 401 and call("/api/status", key=K)[0] == 200, "the key can be required for everything"); m.require_key = False
    # agents: a key that can read but not change anything
    AKEY = m.agent_key(); ok(len(AKEY) > 30 and AKEY != K, "separate agent key")
    ok(all(call(x)[0] == 401 and call(x, key=AKEY)[0] == 200 and call(x, key=K)[0] == 200 for x in ("/api/drones", "/api/events")), "drones and events always need a key")
    ok(all(call(x, key=AKEY)[0] == 401 for x in ("/api/admin/config", "/api/admin/log", "/api/admin/drones", "/api/admin/system")), "agent key can't see settings or log")
    m.require_key = True
    ok(all(call(x, key=AKEY)[0] == 200 for x in ("/api/status", "/api/alerts", "/api/devices", "/api/returning", "/api/probes", "/api/adsb", "/api/openapi.json")), "agent key reads everything else")
    ok(all(call(x, b, AKEY)[0] == 401 for x, b in (("/api/whitelist/ssid", {"ssid": "x"}), ("/api/baseline/classify", {"mac": "AA:00:00:00:00:01", "classification": "ignored"}), ("/api/admin/config", {"map": {}}), ("/api/admin/drones/mode", {"enabled": True}))), "agent key changes nothing")
    m.require_key = False
    r = urllib.request.Request("http://127.0.0.1:18088/api/events", headers={"Authorization": "Bearer " + AKEY}); ok(json.load(urllib.request.urlopen(r, timeout=5))["note"], "bearer token works")
    api = call("/api/openapi.json", key=AKEY)[1]; ok(all(call(x, key=AKEY)[0] == 200 for x in api["paths"]), "every documented address exists")
    ok(call("/api/events?after=x", key=AKEY)[0] == 400 and call("/api/drones?hours=x", key=AKEY)[0] == 400 and call("/api/events?after=-1", key=AKEY)[1]["reset"] is False, "bad agent requests")
    at = call("/api/events?types=device", key=AKEY)[1]["cursor"]; m.log_alert({"alert_type": "HIGH_PROXIMITY", "mac": "AA:00:00:00:00:01", "description": "x", "epoch": 5})
    e = call(f"/api/events?after={at}", key=AKEY)[1]["events"]; ok([(x["type"], x["time"], x["data"]["mac"]) for x in e] == [("device.high_proximity", 5, "AA:00:00:00:00:01")], "alerts are events too")
    # the MCP server
    import os, subprocess
    (tmp / "agentkey").write_text(AKEY)
    def mcp(*lines, **env):
        p = subprocess.run([sys.executable, "-B", str(here.parent / "cyt_mcp.py")], input="".join((x if isinstance(x, str) else json.dumps({"jsonrpc": "2.0", **x})) + "\n" for x in lines), capture_output=True, text=True, timeout=30, env={**os.environ, "CYT_URL": "http://127.0.0.1:18088", "KEY_FILE": str(tmp / "agentkey"), **env})
        ok(p.returncode == 0 and not p.stderr, "MCP server ends cleanly " + p.stderr[-300:]); out = [json.loads(x) for x in p.stdout.splitlines()]; return {x["id"]: x for x in out}
    tool = lambda i, name, **a: {"id": i, "method": "tools/call", "params": {"name": name, "arguments": a}}
    r = mcp({"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}, {"method": "notifications/initialized"}, {"id": 2, "method": "tools/list"}, "{broken", {"id": 3, "method": "nope"}, {"id": 4, "method": "initialize", "params": {"protocolVersion": "1999"}}, {"id": 5, "method": "ping"})
    ok(r[1]["result"]["protocolVersion"] == "2025-03-26" and r[4]["result"]["protocolVersion"] == "2025-11-25" and r[None]["error"]["code"] == -32700 and r[3]["error"]["code"] == -32601 and r[5]["result"] == {}, "MCP basics")
    names = [t["name"] for t in r[2]["result"]["tools"]]; ok(all(t["annotations"]["readOnlyHint"] and t["inputSchema"]["type"] == "object" for t in r[2]["result"]["tools"]), "MCP tools are marked read-only")
    r = mcp(*(tool(i, x) for i, x in enumerate(names))); ok(len(r) == len(names) and all(not x["result"]["isError"] and json.loads(x["result"]["content"][0]["text"]) for x in r.values()), "every MCP tool answers with its defaults")
    r = mcp(tool(1, "get_events", after=at, wait=0), tool(2, "find_devices", q="fridge"), tool(3, "find_devices", limit="5"), tool(4, "list_drones", hours=0), tool(5, "get_status", x=1), tool(6, "nope"))
    ok("HIGH_PROXIMITY" in r[1]["result"]["content"][0]["text"] and "Fridge" in r[2]["result"]["content"][0]["text"] and all(r[i]["result"]["isError"] for i in (3, 4, 5)) and r[6]["error"], "MCP arguments")
    ok("KEY_FILE" in mcp(tool(1, "get_status"), KEY_FILE="/nonexistent")[1]["result"]["content"][0]["text"] and mcp(tool(1, "get_status"), CYT_URL="http://127.0.0.1:1")[1]["result"]["isError"], "MCP problems are explained")
    # night hours use the chosen zone
    class FakeDT(new.datetime):
        @classmethod
        def now(cls, tz=None): return new.datetime(2026, 12, 20, 0, 35) if tz is None else new.datetime(2026, 12, 20, 0, 35, tzinfo=new.timezone.utc).astimezone(tz)
    real = new.datetime; probe = {"mac": "AA:00:00:00:00:99", "first_time": now, "last_time": now, "strongest_signal": -80, "manuf": "", "type": "", "probed_ssids": [], "is_randomized": False}
    tz = m.tz
    try:
        new.datetime = FakeDT
        a = m.evaluate_threats(probe); m.tz = None; b = m.evaluate_threats(probe)
    finally: new.datetime = real; m.tz = tz
    ok(not a and [x["alert_type"] for x in b] == ["NIGHT_WATCH_ACTIVITY"], "00:35 UTC is 4:35 PM in Los Angeles, not night")
    # visits
    V = {"mac": "AA:00:00:00:00:77", "phyname": "IEEE802.11", "type": "Wi-Fi Client", "first_time": now-9000, "strongest_signal": -60, "manuf": "V", "dev_name": "", "adv_ssids": [], "probed_ssids": [], "is_randomized": False}
    for t in (now-9000, now-8900, now-8900, now-5000, now-100): m.update_baseline_device({**V, "last_time": t})
    ok(m.baseline[V["mac"]]["visits"] == 3 and len(m.baseline[V["mac"]]["recent_visits"]) == 3, "visits counted")
    ok([x["mac"] for x in call("/api/returning")[1]["devices"]] == [V["mac"]], "returning list")
    # learn + undo
    unknown = {k for k, v in m.baseline.items() if v["classification"] == "unknown"}
    alerts = call("/api/alerts?limit=5000")[1]["count"]
    ok(call("/api/admin/learn", {"x": 1}, K)[0] == 200, "learn starts")
    until(lambda: m.job["state"] == "done", "learn finishes")
    ok(m.baseline["AA:00:00:00:00:02"]["classification"] == "stationary_baseline", "learn marks unknowns")
    ok(m.baseline[A]["classification"] == "ignored", "learn leaves manual classes")
    ok(call("/api/admin/learn/undo", {"x": 1}, K)[0] == 200, "undo starts"); until(lambda: m.job["name"] == "undo" and m.job["state"] == "done", "undo finishes")
    ok({k for k, v in m.baseline.items() if v["classification"] == "unknown"} == unknown and call("/api/alerts?limit=5000")[1]["count"] >= alerts, "undo restores devices and alerts")
    call("/api/admin/learn/undo", {"x": 1}, K); until(lambda: m.job["state"] == "failed", "second undo is refused")
    # readers while the scan thread writes
    errs = []
    def hammer(p):
        for _ in range(40):
            s, _b = call(p)
            if s != 200: errs.append((p, s))
    ts = [threading.Thread(target=hammer, args=(p,)) for p in ("/api/devices", "/api/probes", "/api/returning", "/api/alerts", "/api/status")]
    [t.start() for t in ts]
    for i in range(40): m.execute_scan(0, True); m.update_baseline_device({**V, "mac": f"AB:00:00:00:00:{i:02X}", "last_time": now})
    [t.join() for t in ts]; ok(not errs, f"concurrent reads: {errs[:3]}")
    # reverse reader across block edges
    f = tmp / "r"; rows = [("é%d" % i) * (i % 9 + 1) for i in range(500)]; f.write_text("\n".join(rows) + "\n")
    ok([x.decode() for x in new.iter_lines_reverse(f, 7)] == rows[::-1], "reverse reader")
    print(f"all {n} checks passed")
finally:
    shutil.rmtree(tmp, ignore_errors=True)
