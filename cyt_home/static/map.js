"use strict";
// Drone map. Each drone and its operator share one color and one number; no two drones share a color.
const DroneMap = (() => {
  // 12 colors that stay apart on both the street and satellite maps, then evenly spread hues for any further drones
  const COLORS = ["#e6194b", "#0057ff", "#ff8c00", "#8a2be2", "#00843d", "#ff2fd0", "#6b3e00", "#00a6b4", "#8c0030", "#708000", "#1b1f6b", "#c79a00"];
  const color = i => i < COLORS.length ? COLORS[i] : `hsl(${(i * 137.508) % 360} ${i % 2 ? 90 : 65}% ${[38, 52, 28][i % 3]}%)`;
  const NS = "http://www.w3.org/2000/svg";
  const BLANK = "data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw==";
  let map, marks = {}, fitted = false;

  function shape(kind, col, heading) {
    const svg = document.createElementNS(NS, "svg");
    const add = (tag, at) => { const e = document.createElementNS(NS, tag); for (const k in at) e.setAttribute(k, at[k]); svg.append(e); };
    for (const [k, v] of Object.entries({ viewBox: "0 0 40 40", width: 36, height: 36, "aria-hidden": "true" })) svg.setAttribute(k, v);
    const line = { stroke: "#fff", "stroke-width": 2, fill: col };
    if (kind === "drone") {
      if (Number.isFinite(heading)) add("path", { d: "M20 0 26 9H14z", ...line, transform: `rotate(${heading} 20 20)` });
      for (const w of ["#fff", col]) add("path", { d: "M11 11 29 29M29 11 11 29", stroke: w, "stroke-width": w === "#fff" ? 7 : 4, "stroke-linecap": "round" });
      for (const [cx, cy] of [[11, 11], [29, 11], [11, 29], [29, 29]]) add("circle", { cx, cy, r: 5.5, ...line });
      add("circle", { cx: 20, cy: 20, r: 5, ...line });
    } else {
      add("path", { d: "M7 37c0-10 5-15 13-15s13 5 13 15z", ...line });
      add("circle", { cx: 20, cy: 12, r: 8, ...line });
    }
    return svg;
  }
  function icon(kind, d, old, shift) {
    const box = document.createElement("div"), label = document.createElement("b"), text = document.createElement("i");
    box.className = "mk" + (old ? " old" : ""); box.style.color = color(d.color);
    text.textContent = (kind === "drone" ? "Drone " : "Operator ") + (d.color + 1); label.append(text);
    if (shift) label.style.top = 50 + shift * 2.4 + "%";  // keep stacked operators' labels apart
    box.append(shape(kind, color(d.color), d.heading), label);
    return L.divIcon({ html: box, className: "", iconSize: [36, 36], iconAnchor: [18 - shift, 18], popupAnchor: [shift, -16] });
  }
  const credit = text => { const s = document.createElement("span"); s.textContent = text; return s.innerHTML; };  // Leaflet treats credits as HTML
  function satelliteButton(m) {
    const read = () => { try { return localStorage.getItem("cyt.sat") === "1"; } catch { return false; } };
    const opts = { minZoom: m.satellite_min_zoom, maxZoom: 22, errorTileUrl: BLANK };
    const layers = [L.tileLayer(`/tile/satellite/{z}/{x}/{y}?v=${m.version}`, { ...opts, maxNativeZoom: m.satellite_max_zoom, zIndex: 2, attribution: credit(m.satellite_attribution) })];
    if (m.labels) layers.push(L.tileLayer(`/tile/labels/{z}/{x}/{y}?v=${m.version}`, { ...opts, maxNativeZoom: m.street_max_zoom, zIndex: 3 }));
    const control = L.control({ position: "topright" });
    control.onAdd = () => {
      const b = L.DomUtil.create("button", "sat-btn");
      b.type = "button"; b.textContent = "Satellite"; b.title = "Aerial photo view";
      const apply = on => { layers.forEach(l => on ? l.addTo(map) : l.remove()); b.setAttribute("aria-pressed", String(on)); };
      L.DomEvent.disableClickPropagation(b);
      L.DomEvent.on(b, "click", () => { const on = b.getAttribute("aria-pressed") !== "true"; try { localStorage.setItem("cyt.sat", on ? "1" : "0"); } catch { /* private mode */ } apply(on); });
      apply(read());
      return b;
    };
    control.addTo(map);
  }
  function open(box, m) {
    marks = {}; fitted = false;
    let at = [m.start_lat, m.start_lon], zoom = m.start_zoom;
    try { const s = JSON.parse(localStorage.getItem("cyt.view")); if (s) { at = [s[0], s[1]]; zoom = s[2]; } } catch { /* first visit */ }
    map = L.map(box, { zoomAnimation: false }).setView(at, zoom);
    L.tileLayer(`/tile/street/{z}/{x}/{y}?v=${m.version}`, { maxZoom: Math.max(19, m.street_max_zoom), maxNativeZoom: m.street_max_zoom, errorTileUrl: BLANK, attribution: credit(m.street_attribution) }).addTo(map);
    L.control.scale().addTo(map);
    if (m.satellite) satelliteButton(m);
    map.on("moveend", () => { try { const c = map.getCenter(); localStorage.setItem("cyt.view", JSON.stringify([c.lat, c.lng, map.getZoom()])); } catch { /* private mode */ } });
  }
  function close() { if (map) { map.stop(); map.remove(); map = null; } }
  function points(d) { return [d.track.at(-1)?.slice(1, 3), d.operator].filter(Boolean); }
  function fit(drones) { const p = drones.flatMap(points); if (map && p.length) map.fitBounds(p, { padding: [60, 60], maxZoom: 16, animate: false }); }
  function update(drones, now, details) {
    if (!map) return;
    const keep = new Set(), spots = [];
    const put = (key, make, change) => { keep.add(key); if (!marks[key]) marks[key] = make().addTo(map); change(marks[key]); };
    for (const d of drones) {
      const col = color(d.color), old = now - d.last_seen > 60, here = d.track.at(-1)?.slice(1, 3);
      const path = d.track.map(p => [p[1], p[2]]);
      if (path.length > 1) {
        put(d.id + "/edge", () => L.polyline(path, { color: "#fff", weight: 6, opacity: .7, interactive: false }), m => m.setLatLngs(path));
        put(d.id + "/path", () => L.polyline(path, { weight: 3, interactive: false }), m => { m.setLatLngs(path); m.setStyle({ color: col, opacity: old ? .55 : 1 }); });
      }
      if (here && d.operator) put(d.id + "/link", () => L.polyline([here, d.operator], { weight: 2, dashArray: "4 7", interactive: false }), m => { m.setLatLngs([here, d.operator]); m.setStyle({ color: col }); });
      const pin = (kind, at) => {
        // two operators standing at one spot must both stay visible
        const shift = kind === "operator" ? 26 * spots.filter(s => map.distance(s, at) < 5).length : 0;
        if (kind === "operator") spots.push(at);
        const name = (kind === "drone" ? "Drone " : "Operator ") + (d.color + 1), look = [d.color, old, shift, kind === "drone" ? d.heading : ""].join();
        put(d.id + "/" + kind, () => L.marker(at, { icon: icon(kind, d, old, shift), title: name, alt: name, zIndexOffset: kind === "drone" ? 500 : 0 }).bindPopup(() => details(marks[d.id + "/" + kind].drone, kind), { minWidth: 230, maxWidth: 280 }), m => {
          m.drone = d; m.setLatLng(at);
          if (m.look !== look) { m.look = look; m.setIcon(icon(kind, d, old, shift)); }
        });
      };
      if (d.operator) pin("operator", d.operator);
      if (here) pin("drone", here);
    }
    for (const k in marks) if (!keep.has(k)) { marks[k].remove(); delete marks[k]; }
    if (!fitted && drones.some(d => points(d).length)) { fitted = true; fit(drones); }
  }
  function focus(d) { const m = marks[d.id + "/drone"] || marks[d.id + "/operator"]; if (m) { map.setView(m.getLatLng(), Math.max(map.getZoom(), 15), { animate: false }); m.openPopup(); } }
  return { open, close, update, fit, focus, color };
})();
