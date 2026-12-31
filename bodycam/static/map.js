"use strict";
{
  // The usual US map: Albers equal-area, with Alaska and Hawaii moved below
  // the Southwest. Everything is drawn on this flat plane, not on a globe.
  const rad = Math.PI / 180;
  const albers = (south, north, lon0, lat0, scale, dx, dy) => {
    const n = (Math.sin(south * rad) + Math.sin(north * rad)) / 2;
    const c = Math.cos(south * rad) ** 2 + 2 * n * Math.sin(south * rad);
    const rho = (lat) => Math.sqrt(c - 2 * n * Math.sin(lat * rad)) / n;
    return (lon, lat) => {
      const turn = n * (lon - lon0) * rad;
      return L.latLng(dy + scale * (rho(lat0) - rho(lat) * Math.cos(turn)), dx + scale * rho(lat) * Math.sin(turn));
    };
  };
  const mainland = albers(29.5, 45.5, -96, 38, 1000, 0, 0);
  const alaska = albers(55, 65, -154, 62, 350, -308, -166);
  const hawaii = albers(8, 18, -157, 20.5, 1000, -168, -189);
  const flat = (lon, lat) => {
    if (lon > 0) lon -= 360; // The Aleutians cross the date line.
    if (lat > 50) return alaska(lon, lat);
    return lon < -140 ? hawaii(lon, lat) : mainland(lon, lat);
  };

  const box = document.getElementById("map");
  const country = L.latLngBounds([-230, -366], [246, 350]);
  const map = L.map("map", {
    crs: L.CRS.Simple, zoomSnap: 0, minZoom: -3, maxZoom: 5, maxBounds: country, maxBoundsViscosity: 1,
    scrollWheelZoom: false, zoomControl: false, attributionControl: false,
    dragging: !L.Browser.mobile, // One finger scrolls the page; two move the map.
  });
  let around = []; // the places this page is about
  // Zoomed in, a state on the coast may stand in the middle.
  const hold = (loose) => map.setMaxBounds(loose ? country.pad(0.5) : country);
  const settle = () => {
    hold(false);
    map.setMinZoom(-3);
    map.fitBounds(country, { animate: false, padding: [12, 12] });
    map.setMinZoom(map.getZoom());
    if (around.length) {
      hold(true);
      map.fitBounds(around, { maxZoom: map.getMinZoom() + 1.8, padding: [50, 50], animate: false });
    }
  };
  settle();
  L.control.zoom({ position: "bottomright" }).addTo(map);
  const get = (url) => fetch(url).then((r) => (r.ok ? r.json() : Promise.reject(r.status)));
  const pins = L.layerGroup().addTo(map);
  let places = [], quiet = [];

  // A pin leads to its place's page, with the kind and the dates that are chosen here.
  function go(path) {
    const kept = [...new URLSearchParams(location.search)].filter(([k]) => ["topic", "days", "here", "unproven"].includes(k));
    location.href = path + (kept.length ? `?${new URLSearchParams(kept)}` : "");
  }

  // Pins that would overlap at this zoom become one. Places come biggest first.
  function draw() {
    const groups = [];
    for (const p of places) {
      const at = map.latLngToLayerPoint(p.at);
      const near = groups.find((g) => g.at.distanceTo(at) < 34);
      if (near) near.places.push(p);
      else groups.push({ at, places: [p] });
    }
    pins.clearLayers();
    for (const { places: group } of groups) {
      const incidents = group.reduce((n, p) => n + p.incidents, 0);
      const size = Math.min(38, 20 + 2.6 * Math.log2(incidents));
      const title = `${group.length > 1 ? `${group.length} places near ${group[0].name}` : group[0].name}: ${incidents}`;
      const badge = document.createElement("div");
      badge.className = "pin";
      badge.style.width = badge.style.height = `${size}px`;
      badge.textContent = incidents;
      L.marker(group[0].at, {
        title, alt: title, icon: L.divIcon({ html: badge, className: "", iconSize: [size, size] }),
      }).on("click", () => {
        if (group.length > 1 && map.getZoom() < map.getMaxZoom()) {
          map.fitBounds(group.map((p) => p.at), { padding: [60, 60] });
        } else go(group[0].path);
      }).addTo(pins);
    }
    // An agency with a channel of its own, but nothing confirmed from it.
    for (const p of quiet) {
      const at = map.latLngToLayerPoint(p.at);
      if (groups.some((g) => g.at.distanceTo(at) < 26)) continue;
      L.marker(p.at, {
        title: p.name, alt: p.name, zIndexOffset: -1000, icon: L.divIcon({ html: '<div class="dot"></div>', className: "", iconSize: [20, 20] }),
      }).on("click", () => go(p.path)).addTo(pins);
    }
  }
  map.on("zoomend", () => {
    hold(map.getZoom() > map.getMinZoom() + 0.3);
    draw();
  });
  map.on("resize", settle);

  get("/static/vendor/us-states.json").then((states) =>
    L.geoJSON(states, {
      interactive: false,
      filter: (f) => !/Puerto|Virgin Islands|Guam|Mariana|Samoa/.test(f.properties.name),
      coordsToLatLng: ([lon, lat]) => flat(lon, lat),
    }).addTo(map));
  get(box.dataset.places).then((body) => {
    [places, quiet] = [body.places, body.quiet].map((list) => list.map((p) => ({ ...p, at: flat(p.lon, p.lat) })));
    around = "zoom" in box.dataset ? [...places, ...quiet].map((p) => p.at) : [];
    if (box.dataset.near) {
      const [lat, lon] = box.dataset.near.split(",").map(Number);
      const here = flat(lon, lat);
      const closest = places.map((p) => p.at).sort((a, b) => map.distance(here, a) - map.distance(here, b)).slice(0, 4);
      around = [here, ...closest];
      L.marker(here, { interactive: false, icon: L.divIcon({ html: "\u00d7", className: "here", iconSize: [20, 20] }) }).addTo(map);
    }
    if (around.length) settle();
    draw();
  }).catch(() => {});
}
