"use strict";
{
  // One view per release, per browser, per day. The day is kept in the browser
  // only; the server stores a number and nothing about who watched.
  const id = new URLSearchParams(location.search).get("id");
  const key = `viewed:${id}`;
  const today = new Date().toDateString();
  const count = () => {
    if (document.hidden) return; // Opened in a background tab: wait until it is seen.
    document.removeEventListener("visibilitychange", count);
    try {
      if (localStorage.getItem(key) === today) return;
      localStorage.setItem(key, today);
    } catch {} // Storage can be switched off. The view still counts.
    fetch(`/api/view?${new URLSearchParams({ id })}`, { method: "POST", keepalive: true })
      .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
      .then(({ views }) => { document.getElementById("views").textContent = views.toLocaleString("en-US"); })
      .catch(() => {});
  };
  document.addEventListener("visibilitychange", count);
  count();
}
