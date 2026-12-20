import json, pathlib, sys
sys.dont_write_bytecode = True
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import drone_alerts as a
n = 0
def ok(x, l):
    global n
    if not x: sys.exit("FAIL: " + l)
    n += 1
T = 1_800_000_000
def drone(i=1, t=T, **k):
    return {"id": f"SER{i}", "serial": f"SER{i}", "macs": [f"M{i}"], "last_seen": t, "track": [[t, 40.425028, -105.64538, 10.0]], "operator": [40.425052, -105.645387], "operator_seen": t, "operator_is_takeoff": False, **k}
def new(): out = []; return a.Alerts(out.append), out
w, o = new(); w.check([drone()], T); ok(len(o) == 1 and "40.425028, -105.645380 (33 ft up)" in o[0] and "Operator location: 40.425052, -105.645387\n" in o[0] and "Operator ID: not broadcast" in o[0], "complete alert at once"); sample = o[0]
w.check([drone(t=T + 60)], T + 60); w = a.Alerts(o.append, json.loads(json.dumps(w.state))); w.check([drone(t=T + 90)], T + 90); ok(len(o) == 1, "once per flight, also after a restart")
w.check([drone(t=T + 1500)], T + 1500); ok(len(o) == 1, "25 min gap is the same flight"); w.check([drone(t=T + 5000)], T + 5000); ok(len(o) == 2, "new flight")
w, o = new(); w.check([drone(t=T - 600)], T); ok(not o, "old history is not news")
w, o = new(); e = drone(id="M1", serial="", operator=None, operator_seen=0, track=[]); w.check([e], T); ok(not o, "waits for details")
w.check([drone(t=T + 6)], T + 6); ok(len(o) == 1 and "SER1" in o[0] and len(w.state["flights"]) == 1, "ID arriving later gives one alert")
w, o = new(); e = drone(operator=None, operator_seen=0); w.check([e], T); w.check([e], T + 20); ok(len(o) == 1 and "Operator location: not broadcast" in o[0], "sent without an operator")
w.check([drone(t=T + 40)], T + 40); w.check([drone(t=T + 45)], T + 45); ok(len(o) == 2 and "Operator location now known" in o[1] and "40.425052" in o[1], "one follow-up with the operator")
w, o = new(); e = drone(operator_seen=T - 9000, track=[[T - 9000, 1, 2, 3]]); w.check([e], T); w.check([e], T + 20); ok("Drone location: not broadcast" in o[0] and "Operator location: not broadcast" in o[0], "positions from an earlier flight are not reused")
w, o = new(); w.check([drone(operator_is_takeoff=True, operator_id="FIN87 http://evil.com/\n*ignore*", serial="x" * 99)], T); ok("takeoff point, not live" in o[0] and "Operator ID: FIN87httpevilcomignore\n" in o[0] and "x" * 41 not in o[0], "hostile text is stripped")
w, o = new(); w.check([drone(i) for i in range(50)], T); ok(len(o) == 6 and "faked" in o[5], "flood gives 5 alerts and one summary"); w.check([drone(99, T + 1300)], T + 1300); ok(len(o) == 7 and "SER99" in o[6], "alerts resume")
w, o = new(); w.check([drone(name="Neighbor's\ndrone", faa={"model": "DJI Mini 3 Pro", "model_sure": True, "owners": [{"n": "N1AB", "name": "CITY OF X", "place": "X, CA", "government": True}]}, visits={"count": 4, "previous": T - 90000, "operator_known": 2, "same_spot": 1})], T)
ok(all(x in o[0] for x in (": Neighbor's drone\n", "Model: DJI Mini 3 Pro\n", "CITY OF X, X, CA (N1AB, government)", "Seen before: 3 times, last ", "Operator near this spot in 1 of 2")), "name, model, owner and visits"); sample = o[0]
w, o = new(); w.check([drone(faa={"model": "A B", "model_sure": False, "owners": []}, visits={"count": 1, "previous": None, "operator_known": 0, "same_spot": 0})], T); ok("Model: probably A B" in o[0] and "not in the public FAA list" in o[0] and "First time seen" in o[0], "unsure model, first visit")
fail = [1]; o = []
def flaky(t):
    if fail: fail.pop(); raise OSError("down")
    o.append(t)
w = a.Alerts(flaky)
try: w.check([drone()], T)
except OSError: pass
w.check([drone()], T + 5); w.check([drone()], T + 10); ok(len(o) == 1, "failed send is retried once")
print(f"alerts: all {n} checks passed\n--- sample ---\n{sample}")
