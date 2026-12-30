"use strict";
{
  const params = new URLSearchParams(location.search);
  const map = L.map("map", { zoomSnap: 0.25, minZoom: 2, maxZoom: 11, scrollWheelZoom: false });
  map.attributionControl.setPrefix(false);
  map.fitBounds([[24.5, -125], [49.5, -66.5]]);
  const get = (url) => fetch(url).then((r) => (r.ok ? r.json() : Promise.reject(r.status)));
  const pins = L.layerGroup().addTo(map);
  const nameOf = (p) => (p.located ? `${p.city}, ${p.state}` : p.state);
  let places = [];

  // Pins that would overlap at this zoom become one. Places come biggest first.
  function draw() {
    const groups = [];
    for (const p of places) {
      const at = map.latLngToLayerPoint([p.lat, p.lon]);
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
      L.marker([group[0].lat, group[0].lon], {
        title, alt: title, icon: L.divIcon({ html: badge, className: "", iconSize: [size, size] }),
      }).on("click", () => {
        if (names.length > 1 && map.getZoom() < map.getMaxZoom()) {
          map.fitBounds(group.map((p) => [p.lat, p.lon]), { padding: [60, 60] });
          return;
        }
        params.set("location", names[0]);
        params.delete("page");
        location.search = params;
      }).addTo(pins);
    }
  }
  map.on("zoomend", draw);

  get("/static/vendor/us-states.json").then((states) => L.geoJSON(states, { interactive: false }).addTo(map));
  get("/api/places" + location.search).then((body) => {
    places = body.places;
    if (places.length && params.get("location")) {
      map.fitBounds(places.map((p) => [p.lat, p.lon]), { maxZoom: 6, padding: [30, 30] });
    }
    draw();
  }).catch(() => {});
}
