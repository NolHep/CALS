"use strict";
{
  // What this browser remembers. Storage can be switched off, so nothing depends on it.
  const kept = (name, otherwise) => {
    try { return JSON.parse(localStorage.getItem(name)) ?? otherwise; } catch { return otherwise; }
  };
  const keep = (name, value) => {
    try { localStorage.setItem(name, JSON.stringify(value)); } catch {}
  };

  // Mark what was added since the last visit. A visit ends with half an hour away.
  const now = Date.now();
  const visit = kept("visit", { last: now, since: null });
  if (now - visit.last > 30 * 60 * 1000) visit.since = visit.last;
  keep("visit", { last: now, since: visit.since });
  if (visit.since) {
    for (const row of document.querySelectorAll("[data-seen]")) {
      if (Date.parse(row.dataset.seen) > visit.since) {
        const mark = document.createElement("span");
        mark.className = "new";
        mark.textContent = " New";
        row.querySelector("h3").append(mark);
      }
    }
  }

  // Saved videos
  const link = document.querySelector('header a[href="/saved"]');
  const show = () => {
    const saved = kept("saved", []);
    link.textContent = saved.length ? `Saved (${saved.length})` : "Saved";
    link.href = saved.length ? `/saved?v=${saved.join(",")}` : "/saved";
    for (const b of document.querySelectorAll("[data-save]")) {
      b.textContent = saved.includes(b.dataset.save) ? "Saved" : "Save";
      b.setAttribute("aria-pressed", saved.includes(b.dataset.save));
      b.hidden = false;
    }
  };
  const toggle = (key) => {
    const saved = kept("saved", []);
    keep("saved", saved.includes(key) ? saved.filter((k) => k !== key) : [key, ...saved]);
    show();
  };
  if (document.querySelector("[data-list]")) {
    const mine = kept("saved", []);
    for (const row of document.querySelectorAll("[data-key]")) {
      if (!mine.includes(row.dataset.key)) continue;
      const b = document.createElement("button");
      b.dataset.save = row.dataset.key;
      row.lastElementChild.append(b);
    }
  } else if (location.pathname === "/saved" && !location.search && kept("saved", []).length) {
    location.replace(`/saved?v=${kept("saved", []).join(",")}`);
  }
  document.addEventListener("click", ({ target }) => target.dataset?.save && toggle(target.dataset.save));
  show();

  const say = (button, text) => {
    let line = button.nextElementSibling;
    if (line?.getAttribute("role") !== "status") {
      line = document.createElement("span");
      line.setAttribute("role", "status");
      button.after(line);
    }
    line.className = "quiet";
    line.textContent = ` ${text} `;
  };

  for (const b of document.querySelectorAll("[data-share]")) {
    b.hidden = !(navigator.share || navigator.clipboard);
    b.onclick = async () => {
      const url = document.querySelector("link[rel=canonical]")?.href ?? location.href;
      try {
        if (navigator.share) await navigator.share({ title: document.title, url });
        else {
          await navigator.clipboard.writeText(url);
          say(b, "Link copied");
        }
      } catch {} // Closed without choosing anybody.
    };
  }

  const near = document.getElementById("near");
  if (near && navigator.geolocation) {
    near.hidden = false;
    near.onclick = () => {
      near.disabled = true;
      navigator.geolocation.getCurrentPosition(
        // To a tenth of a degree, some seven miles: enough to sort by, and not where anybody lives.
        ({ coords }) => { location.href = `/?near=${coords.latitude.toFixed(1)},${coords.longitude.toFixed(1)}`; },
        () => { near.disabled = false; say(near, "Your browser did not share a position. Type a ZIP code instead."); },
        { maximumAge: 3600000, timeout: 15000 },
      );
    };
  }

  // Following a place or an agency
  const able = "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
  const apple = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  const post = async (url, body) => {
    const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || "The site could not be reached.");
    return r.json();
  };
  const bytes = (text) => Uint8Array.from(atob(text.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
  const subscription = async (make) => {
    const worker = await navigator.serviceWorker.register("/sw.js");
    await navigator.serviceWorker.ready;
    const have = await worker.pushManager.getSubscription();
    if (have || !make) return have;
    const { key } = await fetch("/api/push-key").then((r) => r.json());
    return worker.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: bytes(key) });
  };
  for (const b of document.querySelectorAll("[data-follow]")) {
    const { follow: about, name } = b.dataset;
    const draw = () => {
      const on = kept("following", []).includes(about);
      b.textContent = on ? `Following ${name}` : `Follow ${name}`;
      b.title = on ? "Press to stop" : "Get a notification when new footage comes out";
      b.setAttribute("aria-pressed", on);
    };
    b.hidden = !able && !apple;
    draw();
    b.onclick = async () => {
      if (!able) {
        say(b, "On an iPhone or iPad, first add this site to the Home Screen from the Share menu. Open it there and press Follow again.");
        return;
      }
      b.disabled = true;
      try {
        if (kept("following", []).includes(about)) {
          const sub = await subscription(false);
          const left = sub ? await post("/api/unfollow", { endpoint: sub.endpoint, about }) : { following: [] };
          keep("following", left.following);
          say(b, "You will not hear of it any more.");
        } else if ((await Notification.requestPermission()) !== "granted") {
          say(b, "Your browser blocks notifications from this site. Its settings for this site can change that.");
        } else {
          const sub = await subscription(true);
          const { p256dh: key, auth: secret } = sub.toJSON().keys;
          keep("following", (await post("/api/follow", { endpoint: sub.endpoint, key, secret, about })).following);
          say(b, `You will get a notification when new footage from ${name} comes out.`);
        }
      } catch (error) {
        say(b, `That did not work. ${error.message}`);
      }
      b.disabled = false;
      draw();
    };
  }
}
