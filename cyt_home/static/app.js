"use strict";
// Device and network names come from strangers' radios, so everything is added as text, never as HTML.
const $ = s => document.querySelector(s);
function el(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (k in e && k !== "list") e[k] = v;
    else e.setAttribute(k, v);
  }
  e.append(...kids.flat().filter(k => k !== null && k !== undefined && k !== false));
  return e;
}
let toastTimer;
function toast(msg, bad) {
  const t = $("#toast"); t.textContent = msg; t.className = bad ? "err" : "";
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { t.textContent = ""; }, bad ? 8000 : 4000);
}
async function api(path, body) {
  let r;
  try {
    r = await fetch("/api/" + path, body === undefined ? { redirect: "manual" } : {
      method: "POST", redirect: "manual", headers: { "Content-Type": "application/json", "X-CYT": "1" }, body: JSON.stringify(body) });
  } catch { throw new Error("No connection"); }
  if (r.type === "opaqueredirect") throw new Error("Your sign-in has expired. Reload the page.");
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.message || "Request failed (" + r.status + ")");
  return data;
}
async function act(button, work, done) {
  if (button) button.disabled = true;
  try { await work(); if (done) toast(done); return true; }
  catch (e) { toast(e.message, true); return false; }
  finally { if (button) button.disabled = false; }
}
const num = n => (n ?? 0).toLocaleString();
const when = s => s ? new Date(s * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "–";
const ago = s => { const m = Math.max(0, Math.round(Date.now() / 60000 - s / 60)); return m < 1 ? "just now" : m < 60 ? m + " min ago" : m < 2880 ? Math.round(m / 60) + " h ago" : Math.round(m / 1440) + " days ago"; };
const span = m => m < 60 ? Math.round(m) + " min" : m < 2880 ? (m / 60).toFixed(1) + " h" : Math.round(m / 1440) + " days";
const sig = d => d < 0 ? d + " dBm" + (d >= -50 ? " (very close)" : d >= -65 ? " (near)" : d <= -80 ? " (faint)" : "") : "no reading";
const CLASS = { unknown: ["Unknown", "o"], household_whitelisted: ["Mine", "g"], stationary_baseline: ["Normal here", ""], stationary_ap: ["Access point", ""], ignored: ["Ignored", ""], adsb_aircraft: ["Aircraft", ""] };
const ALERT = { LOITERING_DEVICE: ["Loitering", "o"], HIGH_PROXIMITY: ["Very close", "r"], NIGHT_WATCH_ACTIVITY: ["Night activity", ""], PROBE_HUNTING: ["Looking for your Wi-Fi", "r"] };
const tag = (map, k) => { const [t, c] = map[k] || [k, ""]; return el("span", { className: "tag " + c }, t); };
const nameOf = d => d.dev_name && d.dev_name !== d.mac ? d.dev_name : d.manuf && !["Unknown", "Randomized"].includes(d.manuf) ? d.manuf : d.is_randomized ? "Randomized address" : "Unknown maker";
const ssids = a => (a || []).join(", ");

function table(heads, rows, empty) {
  if (!rows.length) return el("p", { className: "dim" }, empty);
  return el("table", {}, el("thead", {}, el("tr", {}, heads.map(h => el("th", { scope: "col" }, h)))),
    el("tbody", {}, rows.map(({ cells, open }) => el("tr", { className: open ? "pick" : "", onclick: open },
      cells.map((c, i) => el("td", { "data-l": i ? heads[i] : null }, c))))));
}
const opener = (d, text) => el("button", { className: "link", type: "button", onclick: e => { e.stopPropagation(); device(d.mac); } }, text || nameOf(d));
const ident = d => [opener(d), el("div", { className: "dim mono" }, d.mac)];

// ---------- device window ----------
async function device(mac) {
  let d;
  try { d = (await api("devices?limit=20&q=" + encodeURIComponent(mac))).devices.find(x => x.mac === mac); } catch (e) { return toast(e.message, true); }
  const dlg = $("#dlg");
  if (!d) return toast("CYT has no record of " + mac, true);
  const note = el("input", { value: d.notes || "", maxLength: 200, id: "note" });
  const run = (path, body, msg) => e => act(e.target, () => api(path, body()), msg).then(ok => { if (ok) { dlg.close(); refresh(); } });
  const classify = (c, label, msg) => d.classification !== c && el("button", { onclick: run("baseline/classify", () => ({ mac, classification: c, note: note.value }), msg) }, label);
  const facts = [["Address", d.mac + (d.is_randomized && d.phyname !== "ADSB" ? " (randomized, changes over time)" : "")], ["Maker", d.manuf], ["Type", d.type], ["Strongest signal", sig(d.strongest_signal)],
    ["First seen", when(d.first_seen)], ["Last seen", when(d.last_seen) + ", " + ago(d.last_seen)], ["Scans seen in", num(d.sightings_count)],
    ["Separate visits", d.visits ? num(d.visits) : null], ["Network names", ssids(d.adv_ssids)], ["Looking for", ssids(d.probed_ssids)]].filter(f => f[1]);
  const aircraft = d.phyname === "ADSB";
  dlg.replaceChildren(el("h2", {}, nameOf(d), " ", tag(CLASS, d.classification), d.manual ? el("span", { className: "dim" }, " set by you") : null),
    el("dl", {}, facts.flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v)])),
    (d.recent_visits || []).length ? el("details", {}, el("summary", {}, "Recent visits"), el("ul", {}, [...d.recent_visits].reverse().map(([a, b]) => el("li", {}, when(a) + " for " + span(Math.max(1, (b - a) / 60)))))) : null,
    aircraft ? null : el("p", {}, el("label", { htmlFor: "note", className: "dim" }, "Note"), el("br"), note),
    el("div", { className: "bar" }, aircraft ? null : [
      d.classification !== "household_whitelisted" && el("button", { className: "main", onclick: run("whitelist/mac", () => ({ mac, note: note.value }), "Marked as yours; it won't trigger alerts") }, "This is mine"),
      classify("stationary_baseline", "Normal here", "Marked as normal for this area"),
      classify("ignored", "Ignore", "Ignored; it won't trigger alerts"),
      classify("unknown", "Keep watching", "Marked as unknown; alerts stay on"),
      (d.manual || d.classification === "household_whitelisted") && el("button", { onclick: run("admin/device/reset", () => ({ mac }), "Back to automatic") }, "Undo my choice"),
      el("button", { onclick: run("baseline/classify", () => ({ mac, classification: d.classification, note: note.value }), "Note saved") , hidden: d.classification === "household_whitelisted" && !d.manual }, "Save note")],
      el("button", { onclick: () => dlg.close() }, "Close")));
  if (!dlg.open) dlg.showModal();
}
function confirmBox(title, text, label, go) {
  const dlg = $("#dlg");
  dlg.replaceChildren(el("h2", {}, title), el("p", {}, text), el("div", { className: "bar" },
    el("button", { className: "main", onclick: () => { dlg.close(); go(); } }, label), el("button", { onclick: () => dlg.close() }, "Cancel")));
  dlg.showModal();
}

// ---------- lists with search ----------
const alertRow = a => ({ open: () => device(a.mac), cells: [[tag(ALERT, a.alert_type), el("div", { className: "dim" }, when(a.epoch))], [opener({ ...a, is_randomized: a.is_randomized_mac }), el("div", { className: "dim mono" }, a.mac)], sig(a.signal_dbm), span(a.duration_minutes || 0), ssids(a.probed_ssids)] });
const ALERT_HEADS = ["Alert", "Device", "Signal", "Around for", "Looking for"];
const deviceRow = d => ({ open: () => device(d.mac), cells: [ident(d), tag(CLASS, d.classification), sig(d.strongest_signal), ago(d.last_seen), when(d.first_seen), num(d.visits), ssids([...(d.adv_ssids || []), ...(d.probed_ssids || [])].slice(0, 4))] });
const DEVICE_HEADS = ["Device", "Class", "Signal", "Last seen", "First seen", "Visits", "Network names"];
const state = { devices: { q: "", pick: "", sort: "last_seen", page: 0 }, alerts: { q: "", pick: "", page: 0 }, probes: { q: "", days: "7" }, drones: { hours: "24", list: [] } };
let typing;
function searchBar(st, label, ...more) {
  return el("div", { className: "bar" }, el("input", { type: "search", placeholder: label, "aria-label": label, value: st.q, oninput: e => { st.q = e.target.value; st.page = 0; clearTimeout(typing); typing = setTimeout(refresh, 350); } }), more);
}
function choice(st, key, label, options) {
  return el("select", { "aria-label": label, onchange: e => { st[key] = e.target.value; st.page = 0; refresh(); } }, options.map(([v, t]) => el("option", { value: v, selected: st[key] === v }, t)));
}
function pager(st, shown, more) {
  return el("div", { className: "bar" }, el("button", { disabled: !st.page, onclick: () => { st.page--; refresh(); } }, "Newer"), el("button", { disabled: !more, onclick: () => { st.page++; refresh(); } }, "Older"), el("span", { className: "dim" }, shown));
}

// ---------- sections: build() makes the frame once, load() fills #body ----------
const SIZE = 50;
const body = () => el("div", { id: "body" }, el("p", { className: "dim" }, "Loading…"));
const VIEWS = {
  Overview: {
    every: 15,
    build: () => [body()],
    async load() {
      const [s, a] = await Promise.all([api("status"), api("alerts?limit=8")]);
      const c = s.classifications || {}, tile = (n, t) => el("div", { className: "tile" }, el("b", {}, num(n)), el("span", {}, t));
      const unknown = s.active_unknown_devices || [];
      return [el("div", { className: "bar" }, el("button", { className: "main", onclick: e => act(e.target, () => api("admin/scan", {}), "Scan started").then(() => setTimeout(refresh, 4000)) }, "Scan now"),
        el("span", { className: "dim" }, s.last_scan_iso ? "Last scan " + ago(Date.parse(s.last_scan_iso) / 1000) : "First scan in progress")),
        el("div", { className: "tiles" }, tile(s.unknown_active_count, "unknown nearby now"), tile(s.total_devices_tracked, "tracked in total"), tile(c.stationary_baseline, "normal here"), tile(c.stationary_ap, "access points"), tile(s.whitelisted_count, "marked as yours"), tile(c.adsb_aircraft, "aircraft")),
        el("section", { className: "panel" }, el("h2", {}, "Unknown devices nearby (last 10 minutes)"), table(["Device", "Signal", "Around for", "Looking for"], unknown.map(d => ({ open: () => device(d.mac), cells: [ident(d), sig(d.strongest_signal), span(d.duration_minutes), ssids(d.probed_ssids)] })), "None right now.")),
        el("section", { className: "panel" }, el("h2", {}, "Latest alerts"), table(ALERT_HEADS, a.alerts.map(alertRow), "No alerts."))];
    },
  },
  Alerts: {
    every: 30,
    build: () => [searchBar(state.alerts, "Search address, maker or network", choice(state.alerts, "pick", "Alert type", [["", "All alerts"], ...Object.entries(ALERT).map(([k, v]) => [k, v[0]])])), body()],
    async load() {
      const st = state.alerts, r = await api(`alerts?limit=${SIZE + 1}&offset=${st.page * SIZE}&type=${st.pick}&q=${encodeURIComponent(st.q)}`);
      const rows = r.alerts.slice(0, SIZE);
      return [table(ALERT_HEADS, rows.map(alertRow), "No matching alerts."), pager(st, "Page " + (st.page + 1), r.alerts.length > SIZE)];
    },
  },
  Devices: {
    build: () => [searchBar(state.devices, "Search address, maker, name, note or network", choice(state.devices, "pick", "Class", [["", "All classes"], ...Object.entries(CLASS).filter(([k]) => k !== "adsb_aircraft").map(([k, v]) => [k, v[0]])]),
      choice(state.devices, "sort", "Sort by", [["last_seen", "Last seen"], ["first_seen", "Newest to the area"], ["signal", "Strongest signal"], ["visits", "Most visits"], ["sightings", "Seen most often"]])), body()],
    async load() {
      const st = state.devices, r = await api(`devices?aircraft=0&limit=${SIZE}&offset=${st.page * SIZE}&sort=${st.sort}&classification=${st.pick}&q=${encodeURIComponent(st.q)}`);
      const from = st.page * SIZE;
      return [table(DEVICE_HEADS, r.devices.map(deviceRow), "No matching devices."), pager(st, r.total ? `${num(from + 1)} to ${num(from + r.count)} of ${num(r.total)}` : "", from + r.count < r.total)];
    },
  },
  Returning: {
    build: () => [el("p", { className: "dim" }, "Devices that left for at least 30 minutes and came back, three times or more. Your own devices, access points and ignored devices are left out. Phones that randomize their address usually won't show up as the same device."), body()],
    async load() {
      const r = await api("returning?limit=100");
      return [r.tracking_since ? el("p", { className: "dim" }, "Counting since " + when(r.tracking_since) + ".") : null, table(["Device", "Class", "Visits", "Strongest signal", "Latest visit", "Looking for"], r.devices.map(d => { const v = (d.recent_visits || []).at(-1); return { open: () => device(d.mac), cells: [ident(d), tag(CLASS, d.classification), num(d.visits), sig(d.strongest_signal), v ? when(v[0]) + " for " + span(Math.max(1, (v[1] - v[0]) / 60)) : "–", ssids(d.probed_ssids)] }; }), "None yet.")];
    },
  },
  "Wi-Fi names": {
    build: () => [el("p", { className: "dim" }, "Networks that nearby devices have been searching for. A name shared by several devices is often a common public or provider network."), searchBar(state.probes, "Search network names", choice(state.probes, "days", "Period", [["1", "Last day"], ["7", "Last 7 days"], ["30", "Last 30 days"], ["3650", "All time"]])), body()],
    async load() {
      const st = state.probes, r = await api(`probes?limit=200&days=${st.days}&q=${encodeURIComponent(st.q)}`);
      return [table(["Network", "Devices", "Randomized addresses", "Last seen"], r.probes.map(p => ({ cells: [[el("button", { className: "link", onclick: () => { Object.assign(state.devices, { q: p.ssid, pick: "", page: 0 }); show("Devices"); } }, p.ssid), p.is_home ? el("span", { className: "tag g" }, "yours") : null], num(p.devices), num(p.randomized), ago(p.last_seen)] })), "No matching names."),
        el("p", { className: "dim" }, r.total > r.probes.length ? `Showing ${r.probes.length} of ${num(r.total)} names.` : "")];
    },
  },
  Aircraft: {
    every: 30,
    build: () => [body()],
    async load() {
      const r = await api("adsb?limit=100");
      return [table(["Aircraft", "Type", "Last heard", "First heard"], r.aircraft.map(d => ({ open: () => device(d.mac), cells: [opener(d), d.type, ago(d.last_seen), when(d.first_seen)] })), "No aircraft heard.")];
    },
  },
  Drones: {
    every: 3,
    build: () => [el("div", { id: "droneMode", className: "bar" }), el("div", { id: "map", "aria-label": "Drone map" }),
      el("div", { className: "bar" }, choice(state.drones, "hours", "Show", [["1", "Heard in the last hour"], ["24", "Last 24 hours"], ["168", "Last 7 days"], ["2160", "Everything kept"]]),
        el("button", { onclick: () => DroneMap.fit(state.drones.list) }, "Show all on map"),
        el("button", { onclick: () => confirmBox("Clear the drone history?", "This deletes every saved drone, operator position and track. It can't be undone.", "Clear history", () => act(null, () => api("admin/drones/clear", {}), "History cleared").then(refresh)) }, "Clear history")), body(), el("div", { id: "known" }),
      el("p", { className: "dim" }, "Positions are what each drone broadcasts about itself and can be wrong or faked. This radio hears Wi-Fi Remote ID and DJI's Wi-Fi broadcast. Drones that only use Bluetooth, or broadcast nothing, won't appear.")],
    async opened() {
      const box = $("#map");
      try { const m = await api("map"); if (box.isConnected) { DroneMap.open(box, m); refresh(); } } catch (e) { box.replaceChildren(el("p", { className: "bad" }, "The map can't load: " + e.message)); }
    },
    closed: () => DroneMap.close(),
    async load() {
      const r = await api("admin/drones?hours=" + state.drones.hours);
      if (current !== "Drones") return null;
      state.drones.list = r.drones; modeBar(r.mode, r.now); DroneMap.update(r.drones, r.now, dronePopup); knownDrones(r);
      const where = (d, kind) => kind === "drone" ? d.track.at(-1)?.slice(1, 3) : d.operator;
      const spot = p => p ? p[0].toFixed(5) + ", " + p[1].toFixed(5) : "not broadcast";
      return [table(["Drone", "Status", "Drone position", "Operator position", "Seen", "Last heard"], r.drones.map(d => ({ open: () => DroneMap.focus(d), cells: [
        [swatch(d), el("button", { className: "link", onclick: e => { e.stopPropagation(); DroneMap.focus(d); } }, "Drone " + (d.color + 1)), d.name ? " " + d.name : "", el("div", { className: "dim mono" }, d.id), el("div", { className: "dim" }, droneModel(d)), owners(d) ? el("div", {}, "Registered to " + owners(d)) : null,
          el("button", { className: "link", onclick: e => { e.stopPropagation(); nameDrone(d.id, d.name); } }, d.name ? "Rename" : "Name this drone")],
        [r.now - d.last_seen < 60 ? el("span", { className: "tag g" }, "Live") : null, " ", d.status || ""], spot(where(d, "drone")), [spot(d.operator), d.operator && d.operator_is_takeoff ? el("div", { className: "dim" }, "takeoff point") : null], visits(d), ago(d.last_seen)] })),
        r.mode.enabled ? "No drones heard yet. Listening." : "No drones heard. Turn on the switch above to listen for them properly.")];
    },
  },
  Settings: { build: () => [body()], load: settings },
  Log: {
    every: 10,
    build: () => [el("pre", { className: "log", id: "log", tabIndex: 0, "aria-label": "Output log" }, "Loading…")],
    async load() {
      const r = await api("admin/log?lines=300"), log = $("#log"), end = log.scrollHeight - log.scrollTop - log.clientHeight < 40 || log.textContent === "Loading…";
      log.textContent = r.lines.join("\n"); if (end) log.scrollTop = log.scrollHeight;
      return null;
    },
  },
};

// ---------- drones ----------
const swatch = d => { const s = el("span", { className: "sw" }); s.style.background = DroneMap.color(d.color); return s; };
const droneModel = d => d.faa?.model ? (d.faa.model_sure ? "" : "Probably ") + d.faa.model : [d.maker, d.model].filter(Boolean).join(" ");
const owners = d => (d.faa?.owners || []).map(o => `${o.name}, ${o.place} (${o.n}${o.government ? ", government" : ""})`).join("; ");
const visits = d => {
  const v = d.visits || {}, past = (v.count || 1) - 1;
  if (!past) return "First time";
  return [`${past + 1} flights, previous ${when(v.previous)}`, v.same_spot !== null && v.operator_known ? el("div", { className: "dim" }, `Operator near this spot in ${v.same_spot} of ${v.operator_known} earlier flight${v.operator_known === 1 ? "" : "s"}`) : null];
};
function nameDrone(id, name) {
  const dlg = $("#dlg"), serial = el("input", { id: "droneId", value: id || "", maxLength: 64, readOnly: !!id, autocomplete: "off" }), box = el("input", { id: "droneName", value: name || "", maxLength: 60, autocomplete: "off", placeholder: "Neighbor's drone" });
  const save = text => e => act(e.target, () => api("admin/drones/name", { id: serial.value.trim(), name: text() }), text() ? "Name saved" : "Name removed").then(ok => { if (ok) { dlg.close(); refresh(); } });
  dlg.replaceChildren(el("h2", {}, "Name a drone"), el("p", {}, el("label", { htmlFor: "droneId", className: "dim" }, "Serial number"), el("br"), serial), el("p", {}, el("label", { htmlFor: "droneName", className: "dim" }, "Name"), el("br"), box),
    el("div", { className: "bar" }, el("button", { className: "main", onclick: e => box.value.trim() && serial.value.trim() ? save(() => box.value.trim())(e) : toast("Enter a serial number and a name", true) }, "Save name"), name ? el("button", { onclick: save(() => "") }, "Remove name") : null, el("button", { onclick: () => dlg.close() }, "Cancel")));
  dlg.showModal(); (id ? box : serial).focus();
}
function knownDrones(r) {
  const box = $("#known"), key = JSON.stringify([r.names, r.faa]);
  if (!box || box.dataset.key === key) return;
  box.dataset.key = key;
  const f = r.faa || {};
  box.replaceChildren(el("section", { className: "panel" }, el("h2", {}, "Drones you named"),
    table(["Name", "Serial number", ""], Object.entries(r.names || {}).sort((a, b) => a[1].localeCompare(b[1])).map(([id, name]) => ({ cells: [name, el("span", { className: "mono" }, id), el("button", { onclick: () => nameDrone(id, name) }, "Edit")] })), "None yet. Names also appear in drone alerts."),
    el("div", { className: "bar" }, el("button", { onclick: () => nameDrone("", "") }, "Add by serial number")),
    el("p", { className: "dim" }, f.updated ? `FAA lists updated ${when(f.updated)}: ${num(f.models)} drone models, ${num(f.registered)} registered drones (${num(f.government)} government). Most hobby and many agency drones aren't in the public list.` : "The FAA lists haven't been downloaded yet.")));
}
function dronePopup(d, kind) {
  const ft = m => m === null || m === undefined ? null : Math.round(m * 3.28084) + " ft (" + Math.round(m) + " m)";
  const pos = kind === "drone" ? d.track.at(-1)?.slice(1, 3) : d.operator;
  const facts = kind === "drone"
    ? [["Name", d.name], ["Model", droneModel(d)], ["Owner", owners(d)], ["Serial", d.serial], ["Type", d.type], ["Status", d.status], ["Height", ft(d.height)], ["Altitude", ft(d.altitude)], ["Speed", d.speed === null || d.speed === undefined ? null : Math.round(d.speed * 2.23694) + " mph"], ["Heading", d.heading === null || d.heading === undefined ? null : Math.round(d.heading) + "°"], ["Says", d.description], ["Heard by", [d.source, d.transport].filter(Boolean).join(", ")], ["First heard", when(d.first_seen)]]
    : [["Operator ID", d.operator_id], ["Location", d.operator_is_takeoff ? "Takeoff point, not live" : "Live position"]];
  facts.push(["Position", pos && pos[0].toFixed(5) + ", " + pos[1].toFixed(5)], ["Last heard", ago(d.last_seen)]);
  return el("div", {}, el("strong", {}, swatch(d), (kind === "drone" ? "Drone " : "Operator of drone ") + (d.color + 1)), el("dl", {}, facts.filter(f => f[1]).flatMap(([k, v]) => [el("dt", {}, k), el("dd", {}, v)])));
}
const left = (m, now) => m.until ? "for " + span(Math.max(1, (m.until - now) / 60)) + " more" : "";
function showMode(m, now) {
  const b = $("#mode"), ch = (m.radio?.hop_channels || []), fast = (m.radio?.focus || []);
  b.hidden = !m.enabled && !m.switching_back;
  b.textContent = m.switching_back ? "Switching the radio back to normal scanning…" : `Drone detection is on${m.until ? " " + left(m, now) : ""}. ${fast.length ? `Channel${fast.length === 1 ? "" : "s"} ${fast.join(", ")}, where a drone was just heard, ${fast.length === 1 ? "gets" : "share"} every other turn. The rest goes to scanning ` : "The Wi-Fi radio is scanning "}${ch.length > 6 ? ch.length + " channels" : `only channel${ch.length === 1 ? "" : "s"} ${ch.join(", ")}`}, so perimeter alerts ${ch.length > 6 ? "can miss some" : "will miss most"} other devices.`;
}
function modeBar(m, now) {
  showMode(m, now);
  const box = $("#droneMode"), key = JSON.stringify([m.enabled, m.error]);
  if (!box || box.dataset.key === key) return;
  box.dataset.key = key;
  const flip = e => {
    const on = e.target.checked;
    box.dataset.key = "";  // redraw from what the radio really does, also when switching fails
    act(e.target, () => api("admin/drones/mode", { enabled: on }), on ? "Drone detection is on" : "Back to normal scanning").then(refresh);
  };
  box.replaceChildren(el("label", { className: "switch" }, el("input", { type: "checkbox", role: "switch", checked: m.enabled, onchange: flip }), el("span", { className: "knob" }), "Drone detection"),
    el("span", { className: "dim" }, m.enabled ? "Stays on until you turn it off" : "Off. Normal Wi-Fi scanning"), m.error ? el("span", { className: "bad" }, m.error) : "");
}

// ---------- settings ----------
async function settings() {
  const [c, sys] = await Promise.all([api("admin/config"), api("admin/system")]);
  const inputs = [];
  const field = (path, label, help, input, read) => { inputs.push({ path, input, read, was: read(input) }); input.id = "f-" + path.join("-"); return el("div", { className: "field" }, el("label", { htmlFor: input.id }, label, el("small", {}, help)), input); };
  const number = (path, label, help, value, min, max, step = 1) => field(path, label, help, el("input", { type: "number", value, min, max, step, required: true }), i => i.value === "" ? null : Number(i.value));
  const words = (path, label, help, value) => field(path, label, help, el("input", { value: value || "", maxLength: 200, autocomplete: "off" }), i => i.value.trim());
  const check = (path, label, help, value) => field(path, label, help, el("input", { type: "checkbox", checked: !!value }), i => i.checked);
  const list = (path, label, help, value) => field(path, label, help, el("input", { value: value.join(", "), maxLength: 300, autocomplete: "off" }), i => i.value.split(/[\s,]+/).filter(Boolean).join(","));
  const hour = (path, label, help, value) => field(path, label, help, el("select", {}, [...Array(24).keys()].map(h => el("option", { value: h, selected: h === value }, (h % 12 || 12) + (h < 12 ? " AM" : " PM")))), i => Number(i.value));
  const t = c.thresholds, m = c.mqtt;
  const zones = [...new Set([c.timezone, "", "America/Los_Angeles", "America/Denver", "America/Phoenix", "America/Chicago", "America/New_York", "UTC"])];
  const clockOff = Math.abs(new Date(sys.local_time.slice(0, 16).replace(" ", "T")) - sys.now * 1000) > 3 * 60e3;
  const pick = (path, label, help, value, options) => field(path, label, help, el("select", {}, options.map(([v, text]) => el("option", { value: v, selected: v === value }, text))), i => i.value);
  const secret = (path, label, set) => field(path, label, "Never shown after saving", el("input", { type: "password", autocomplete: "new-password", maxLength: 200, placeholder: set ? "Saved; type to replace" : "Not set" }), i => i.value);
  const wide = f => { f.classList.add("wide"); return f; };
  const tester = (label, run) => {
    const said = el("span", { role: "status" });
    return el("div", { className: "test" }, el("button", { type: "button", onclick: async e => {
      const b = e.currentTarget; b.disabled = true; said.className = "dim"; said.textContent = "Trying…";
      try { said.textContent = (await run()).message; said.className = "ok"; } catch (x) { said.textContent = x.message; said.className = "bad"; }
      b.disabled = false;
    } }, label), said);
  };
  const of = (group, key) => inputs.find(x => x.path[0] === group && x.path[1] === key);
  const now = (group, key) => { const i = of(group, key); return i.read(i.input); };
  const k = c.kismet, mp = c.map;
  const kismet = el("section", { className: "panel" }, el("h2", {}, "Kismet connection"),
    wide(words(["kismet", "url"], "Kismet address", "The address you open Kismet's own page with, like http://127.0.0.1:2501", k.url)),
    pick(["kismet", "auth"], "Login", "Drone detection needs a login that may change the radio", k.auth, [["auto", "Automatic (Kismet on this computer)"], ["password", "Username and password"], ["token", "API token"]]),
    words(["kismet", "username"], "Username", "", k.username), secret(["kismet", "password"], "Password", k.password_set), secret(["kismet", "api_key"], "API token", k.api_key_set),
    pick(["kismet", "read_from"], "Read devices from", "Files include Kismet's history. Use the connection when Kismet runs on another computer", k.read_from, [["files", "Kismet's database files"], ["api", "The Kismet connection"]]),
    wide(words(["kismet_db_path"], "Kismet database files", "Must be inside " + c.kismet_log_dir, c.kismet_db_path)),
    tester("Test connection", () => {
      const auth = now("kismet", "auth"), out = { url: now("kismet", "url"), auth };
      if (auth === "password") { out.username = now("kismet", "username"); if (now("kismet", "password")) out.password = now("kismet", "password"); }
      if (auth === "token" && now("kismet", "api_key")) out.api_key = now("kismet", "api_key");
      return api("admin/kismet/test", out);
    }));
  const showKismet = () => {
    const auth = now("kismet", "auth"), files = now("kismet", "read_from") === "files";
    for (const [key, on] of [["username", auth === "password"], ["password", auth === "password"], ["api_key", auth === "token"]]) of("kismet", key).input.closest(".field").hidden = !on;
    inputs.find(x => x.path[0] === "kismet_db_path").input.closest(".field").hidden = !files;
  };
  kismet.addEventListener("change", showKismet); showKismet();
  const tileAt = zoom => { const z = Math.max(0, Math.min(22, zoom)), n = 2 ** z, r = now("map", "start_lat") * Math.PI / 180; return { z, x: Math.min(n - 1, Math.floor((now("map", "start_lon") + 180) / 360 * n)), y: Math.min(n - 1, Math.floor((1 - Math.asinh(Math.tan(r)) / Math.PI) / 2 * n)) }; };
  const tryMap = key => tester("Test", () => {
    const url = now("map", key), start = now("map", "start_zoom"), low = key === "street_url" ? 0 : now("map", "satellite_min_zoom");
    return api("map/test", { url, ...tileAt(Math.max(start, low)) });
  });
  const maps = el("section", { className: "panel" }, el("h2", {}, "Map"),
    el("p", { className: "dim" }, "Any tile server that uses {z}, {x} and {y} works, including one you host. CYT fetches the pictures itself, so the map server sees this computer and the area you look at, and any key in the address stays private."),
    wide(words(["map", "street_url"], "Street map", "Example: https://tile.openstreetmap.org/{z}/{x}/{y}.png", mp.street_url)), tryMap("street_url"),
    wide(words(["map", "street_attribution"], "Street map credit", "Shown in the map's corner. Most providers require it", mp.street_attribution)),
    number(["map", "street_max_zoom"], "Street map's closest zoom", "Usually 19", mp.street_max_zoom, 1, 22),
    wide(words(["map", "satellite_url"], "Satellite photos", "Optional. Adds a Satellite button to the map", mp.satellite_url)), tryMap("satellite_url"),
    wide(words(["map", "satellite_attribution"], "Satellite credit", "", mp.satellite_attribution)),
    number(["map", "satellite_min_zoom"], "Satellite's widest zoom", "Photos are hidden when zoomed out past this", mp.satellite_min_zoom, 0, 22),
    number(["map", "satellite_max_zoom"], "Satellite's closest zoom", "", mp.satellite_max_zoom, 1, 22),
    wide(words(["map", "labels_url"], "Roads and labels over photos", "Optional. Transparent tiles drawn on top of the photos", mp.labels_url)),
    number(["map", "start_lat"], "Map starts at latitude", "", mp.start_lat, -85, 85, "any"), number(["map", "start_lon"], "Map starts at longitude", "", mp.start_lon, -180, 180, "any"), number(["map", "start_zoom"], "Starting zoom", "", mp.start_zoom, 1, 19),
    el("div", { className: "test" }, el("button", { type: "button", onclick: () => {
      try { const [la, lo, z] = JSON.parse(localStorage.getItem("cyt.view")); for (const [key, v] of [["start_lat", la.toFixed(5)], ["start_lon", lo.toFixed(5)], ["start_zoom", Math.max(1, Math.min(19, Math.round(z)))]]) of("map", key).input.value = v; toast("Filled in. Save settings to keep it"); }
      catch { toast("Open the Drones tab and move the map first", true); }
    } }, "Use my current map view")));
  const pw = el("input", { type: "password", autocomplete: "new-password", placeholder: m.password_set ? "Saved; type to replace" : "Not set" });
  const form = el("form", { onsubmit: async e => {
    e.preventDefault();
    const out = {};
    for (const { path, input, read, was } of inputs) { const v = read(input); if (v === was) continue; if (path.length > 1) (out[path[0]] ??= {})[path[1]] = path[1] === "channels" ? v.split(",") : v; else out[path[0]] = v; }
    if (!Object.keys(out).length) return toast("Nothing changed");
    if (await act(e.submitter, () => api("admin/config", out), "Settings saved")) refresh();
  } },
    el("section", { className: "panel" }, el("h2", {}, "Alerts"),
      number(["thresholds", "loitering_minutes"], "Loitering after (minutes)", "Alert when an unknown device stays this long", t.loitering_minutes, 1, 1440),
      number(["thresholds", "high_proximity_rssi_dbm"], "Very close signal (dBm)", "Alert at this strength or stronger. −40 is closer than −60", t.high_proximity_rssi_dbm, -100, -10),
      hour(["thresholds", "night_watch_start_hour"], "Night watch starts", "Any unknown device triggers an alert during these hours", t.night_watch_start_hour),
      hour(["thresholds", "night_watch_end_hour"], "Night watch ends", "The same hour for both turns night watch off", t.night_watch_end_hour),
      field(["timezone"], "Time zone for night watch", "CYT's clock now: " + sys.local_time, el("select", {}, zones.map(z => el("option", { value: z, selected: z === c.timezone }, z || "The CYT computer's own clock"))), i => i.value),
      number(["thresholds", "auto_baseline_hours_threshold"], "Learn as normal after (hours)", "A device first and last seen this far apart stops triggering alerts", t.auto_baseline_hours_threshold, 0.5, 720, "any")),
    el("section", { className: "panel" }, el("h2", {}, "Scanning"),
      number(["scan_interval_seconds"], "Time between scans (seconds)", "30 to 600", c.scan_interval_seconds, 30, 600),
      check(["verbose_logging"], "Detailed logging", "Adds a line to the log for every scan", c.verbose_logging)),
    kismet,
    el("section", { className: "panel" }, el("h2", {}, "Drone detection"),
      list(["drone", "channels"], "Channels to listen on", "Wi-Fi Remote ID mostly uses 6 and 149, but drones may use others. When one is heard, its channel gets every other turn until 5 minutes after it goes quiet", c.drone.channels),
      number(["drone", "hop_rate"], "Channel changes per second", "Drones broadcast about once a second, so 1 or less works best", c.drone.hop_rate, 0.1, 10, "any"),
      number(["drone", "keep_days"], "Keep drone history (days)", "", c.drone.keep_days, 1, 90),
      check(["drone", "quiet_enabled"], "Quiet hours for drone messages", "Messages wait, then one summary follows. The map keeps recording. Other alerts are not affected", c.drone.quiet_enabled),
      hour(["drone", "quiet_start_hour"], "Quiet hours start", "", c.drone.quiet_start_hour),
      hour(["drone", "quiet_end_hour"], "Quiet hours end", "", c.drone.quiet_end_hour),
      clockOff ? el("p", { className: "warn" }, "CYT's clock says " + sys.local_time + ", which differs from this device. Choose your time zone under Alerts, or quiet hours will start at the wrong time. Night watch uses the same time zone.") : ""),
    maps,
    el("section", { className: "panel" }, el("h2", {}, "Home Assistant (MQTT)"),
      el("p", { className: !m.enabled ? "dim" : c.mqtt_connected ? "ok" : "bad" }, !m.enabled ? "Off" : c.mqtt_connected ? "Connected" : "On, but not connected. Check the broker and login, then the log."),
      check(["mqtt", "enabled"], "Send alerts to Home Assistant", "Adds two CYT sensors there", m.enabled),
      words(["mqtt", "broker"], "Broker address", "", m.broker), number(["mqtt", "port"], "Port", "", m.port, 1, 65535),
      words(["mqtt", "username"], "Username", "", m.username), field(["mqtt", "password"], "Password", "Never shown after saving", pw, i => i.value),
      words(["mqtt", "discovery_prefix"], "Discovery prefix", "Home Assistant's default is homeassistant", m.discovery_prefix), words(["mqtt", "topic_prefix"], "Topic prefix", "", m.topic_prefix)),
    el("div", { className: "bar" }, el("button", { className: "main", type: "submit" }, "Save settings")));

  const listPanel = (title, help, items, label, add, remove) => {
    const input = el("input", { placeholder: label, "aria-label": label, maxLength: 100, required: true });
    return el("section", { className: "panel" }, el("h2", {}, title), el("p", { className: "dim" }, help),
      table(["Name", ""], items.map(x => ({ cells: [x, el("button", { onclick: e => act(e.target, () => remove(x), "Removed").then(ok => ok && refresh()) }, "Remove")] })), "Nothing listed."),
      el("form", { className: "bar", onsubmit: e => { e.preventDefault(); act(e.submitter, () => add(input.value.trim()), "Added").then(ok => ok && refresh()); } }, input, el("button", { type: "submit" }, "Add")));
  };
  const job = sys.job, busy = job.state === "running";
  const start = (path, msg) => act(null, () => api(path, {}), msg).then(refresh);
  if (busy) setTimeout(() => { if (current === "Settings" && !dirty()) refresh(); }, 2000);
  const dirty = () => inputs.some(x => x.read(x.input) !== x.was);
  return [form,
    listPanel("Your Wi-Fi names", "CYT alerts you when an unknown device searches for one of these.", c.whitelist.home_ssids, "Network name", x => api("whitelist/ssid", { ssid: x }), x => api("admin/whitelist/ssid/remove", { ssid: x })),
    listPanel("Your devices", "These never trigger alerts. You can also pick one from the Devices tab.", c.whitelist.household_macs, "Address, like AA:BB:CC:DD:EE:FF", x => api("whitelist/mac", { mac: x }), x => api("admin/device/reset", { mac: x })),
    el("section", { className: "panel" }, el("h2", {}, "Learn what's normal"),
      el("p", { className: "dim" }, "Marks every unknown device in the current Kismet files as normal and clears the alert list. Use it when only familiar devices are around. You can undo the most recent run."),
      job.message || busy ? el("p", {}, busy ? "Working…" : job.message) : null,
      el("div", { className: "bar" }, el("button", { className: "danger", disabled: busy, onclick: () => confirmBox("Mark everything unknown as normal?", "Devices that are unknown now will stop triggering alerts, and the current alerts will be archived.", "Mark as normal", () => start("admin/learn", "Started")) }, "Mark all as normal"),
        el("button", { disabled: busy || !sys.learn_undo_available, onclick: () => start("admin/learn/undo", "Undoing") }, "Undo last run"))),
    el("section", { className: "panel" }, el("h2", {}, "Fixed settings"), el("p", { className: "dim" }, "Shown for reference. Changing these here would cut this page off from CYT or lose its history."),
      el("dl", {}, [["Storage folder", c.storage_dir], ["API", c.api.bind + ", port " + c.api.port]].flatMap(([k, v]) => [el("dt", {}, k), el("dd", { className: "mono" }, v)])),
      el("h2", {}, "Kismet files"), table(["File", "Size", "Updated"], sys.databases.map(f => ({ cells: [f.name, (f.bytes / 1048576).toFixed(0) + " MB", ago(f.modified)] })), "None found."))];
}

// ---------- shell ----------
let current = "", turn = 0, timer;
async function lights() {
  const box = $("#lights"), light = (c, t) => el("span", { className: c }, t);
  try {
    const [s, st] = await Promise.all([api("admin/system"), api("status")]);
    const age = st.last_scan_iso ? (Date.now() - Date.parse(st.last_scan_iso)) / 1000 : 1e9, fresh = age < s.interval_seconds * 2 + 90;
    const newest = s.databases[0]; if (s.drone_mode) showMode(s.drone_mode, s.now);
    box.replaceChildren(light(s.kismet_running ? "ok" : "bad", s.kismet_running ? "Kismet connected" : "Kismet: " + (s.kismet_error || "no answer yet")),
      light(fresh ? "ok" : "bad", fresh ? "CYT scanning" : "CYT scans are late"),
      s.read_from === "api" ? "" : light(newest && Date.now() / 1000 - newest.modified < 900 ? "ok" : "warn", newest ? "Database updated " + ago(newest.modified) : "No Kismet database"),
      ...s.adapters.map(a => light(a.monitor_mode ? "ok" : "bad", a.monitor_mode ? "Wi-Fi radio listening" : "Wi-Fi radio not in monitor mode")),
      st.storage_free_gb !== undefined ? light(st.storage_free_gb > 1 ? "ok" : "warn", st.storage_free_gb + " GB free") : "");
  } catch (e) { box.replaceChildren(light("bad", e.message)); }
}
async function refresh() {
  clearTimeout(timer);
  const mine = ++turn, view = VIEWS[current];
  try {
    const out = await view.load();
    if (mine !== turn) return;
    if (out) $("#body").replaceChildren(...out.filter(Boolean));
  } catch (e) {
    if (mine !== turn) return;
    const b = $("#body"); if (b) b.replaceChildren(el("p", { className: "bad" }, e.message), el("button", { onclick: refresh }, "Try again")); else toast(e.message, true);
  }
  if (view.every) timer = setTimeout(tick, view.every * 1000);
}
// skip automatic updates while hidden, while a window is open, or while keyboard focus is in the list
function tick() { if (document.hidden || $("#dlg").open || $("#body")?.contains(document.activeElement)) timer = setTimeout(tick, 3000); else refresh(); }
function show(name) {
  VIEWS[current]?.closed?.();
  current = VIEWS[name] ? name : "Overview";
  history.replaceState(null, "", "#" + encodeURIComponent(current));
  for (const b of $("#tabs").children) b.textContent === current ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current");
  $("#main").replaceChildren(...VIEWS[current].build());
  VIEWS[current].opened?.();
  refresh();
}
$("#tabs").append(...Object.keys(VIEWS).map(n => el("button", { type: "button", onclick: () => show(n) }, n)));
show(decodeURIComponent(location.hash.slice(1)));
lights(); setInterval(() => document.hidden || lights(), 20000);
