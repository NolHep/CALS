"use strict";
{
  // One view per video, per browser, per day. The day is kept in the browser
  // only; the server stores a number and nothing about who watched.
  const id = document.body.dataset.video;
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

  // A few incidents have hundreds of recordings. Typing leaves the names that match.
  const among = document.getElementById("among");
  if (among) {
    const lists = [...document.querySelectorAll("details")];
    const open = lists.map((d) => d.open);
    among.hidden = false;
    among.addEventListener("input", () => {
      const words = among.value.toLowerCase().split(/\s+/).filter(Boolean);
      let all = 0;
      lists.forEach((d, n) => {
        let left = 0;
        const kind = d.firstElementChild.textContent.toLowerCase();
        for (const li of d.querySelectorAll("li")) {
          const name = `${li.firstChild.textContent} ${kind}`.toLowerCase();
          li.hidden = !words.every((w) => name.includes(w));
          left += !li.hidden;
        }
        d.hidden = words.length > 0 && !left;
        d.open = words.length ? left > 0 : open[n];
        all += left;
      });
      among.parentElement.querySelector("small").textContent = words.length ? `${all.toLocaleString("en-US")} found` : "";
    });
  }
}
