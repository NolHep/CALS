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

  const params = new URLSearchParams(location.search);
  const country = L.latLngBounds([-230, -366], [246, 350]);
  const map = L.map("map", {
    crs: L.CRS.Simple, zoomSnap: 0, minZoom: -3, maxZoom: 5, maxBounds: country, maxBoundsViscosity: 1,
    scrollWheelZoom: false, zoomControl: false, attributionControl: false,
    dragging: !L.Browser.mobile, // One finger scrolls the page; two move the map.
  });
  const settle = () => {
    map.setMinZoom(-3);
    map.fitBounds(country, { animate: false });
    map.setMinZoom(map.getZoom());
  };
  settle();
  L.control.zoom({ position: "bottomright" }).addTo(map);
  const get = (url) => fetch(url).then((r) => (r.ok ? r.json() : Promise.reject(r.status)));
  const pins = L.layerGroup().addTo(map);
  const nameOf = (p) => (p.located ? `${p.city}, ${p.state}` : p.state);
  let places = [], channels = [];

  function go(place) {
    params.set("location", place);
    params.delete("page");
    location.search = params;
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
      const releases = group.reduce((n, p) => n + p.releases, 0);
      const size = Math.min(42, 22 + 3 * Math.log2(releases));
      const names = [...new Set(group.map(nameOf))];
      const title = `${names.length > 1 ? `${names.length} places near ${names[0]}` : names[0]}: ${releases}`;
      const badge = document.createElement("div");
      badge.className = "pin";
      badge.style.width = badge.style.height = `${size}px`;
      badge.textContent = releases;
      L.marker(group[0].at, {
        title, alt: title, icon: L.divIcon({ html: badge, className: "", iconSize: [size, size] }),
      }).on("click", () => {
        if (names.length > 1 && map.getZoom() < map.getMaxZoom()) {
          map.fitBounds(group.map((p) => p.at), { padding: [60, 60] });
        } else go(names[0]);
      }).addTo(pins);
    }
    for (const c of channels) {
      const at = map.latLngToLayerPoint(c.at);
      if (groups.some((g) => g.at.distanceTo(at) < 26)) continue;
      const title = `${c.city}, ${c.state}`;
      L.marker(c.at, {
        title, alt: title, zIndexOffset: -1000, icon: L.divIcon({ html: '<div class="dot"></div>', className: "", iconSize: [20, 20] }),
      }).on("click", () => go(title)).addTo(pins);
    }
  }
  map.on("zoomend", draw);
  map.on("resize", settle);

  get("/static/vendor/us-states.json").then((states) =>
    L.geoJSON(states, {
      interactive: false,
      filter: (f) => !/Puerto|Virgin Islands|Guam|Mariana|Samoa/.test(f.properties.name),
      coordsToLatLng: ([lon, lat]) => flat(lon, lat),
    }).addTo(map));
  get("/api/places" + location.search).then((body) => {
    [places, channels] = [body.places, body.channels].map((list) => list.map((p) => ({ ...p, at: flat(p.lon, p.lat) })));
    const all = [...places, ...channels];
    if (all.length && params.get("location")) {
      map.fitBounds(all.map((p) => p.at), { maxZoom: map.getMinZoom() + 1.5, padding: [60, 60], animate: false });
    }
    draw();
  }).catch(() => {});
}
