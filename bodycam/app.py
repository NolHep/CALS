"""The site's web server."""

from __future__ import annotations

import logging
import os
import re
from collections import Counter
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from email.utils import format_datetime
from urllib.parse import urlencode
from xml.etree import ElementTree as ET

from fastapi import Body, Depends, FastAPI, Form, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware

from . import indexnow, pages, push
from .catalog import SORTS, Catalog, Incident, Place, key_of, locate_zip
from .classify import TOPICS
from .feeds import Fetcher
from .pages import Head, Listing
from .poller import Poller
from .recordings import KINDS
from .registry import Agency, load
from .store import Store, stamp

log = logging.getLogger(__name__)

PAGE_SIZE = 50
MOST_FOLLOWS = 50_000  # Anybody can ask to be told, so there is an end to what is kept.
ABOUT = "Police body camera footage published by US agencies themselves, searchable by place, agency and kind of incident."


def _filters(
    q: str = Query("", max_length=200, description="A place, a ZIP code, an agency or words"),
    location: str = Query("", max_length=80, description="ZIP, state, city, or 'City, ST'"),
    agency: str = Query("", max_length=120),
    topic: str = Query("", max_length=20),
    days: str = Query("", max_length=5, description="Released in the last so many days"),
    sort: str = Query("", max_length=10),
    near: str = Query("", max_length=30, description="Latitude and longitude, such as 29.8,-95.4"),
    here: str = Query("", max_length=1, description="1 for only what can be played on this site"),
    unproven: str = Query("", max_length=1, description="1 to include what is not confirmed as body camera footage"),
) -> dict:
    asked = {"q": q.strip(), "location": location.strip(), "agency": agency, "topic": topic, "days": days, "sort": sort, "near": near}
    return asked | {"here": "1" if here == "1" else "", "unproven": "1" if unproven == "1" else ""}


def _spot(near: str) -> tuple[float, float] | None:
    m = re.fullmatch(r"(-?\d{1,2}(?:\.\d+)?),(-?\d{1,3}(?:\.\d+)?)", near)
    return (float(m[1]), float(m[2])) if m else None


def create_app(
    agencies: list[Agency] | None = None,
    store: Store | None = None,
    fetcher: Fetcher | None = None,
    poll_minutes: int | None = None,
    site: str | None = None,
) -> FastAPI:
    if agencies is None:
        agencies = load()
    store = store or Store(os.environ.get("BODYCAM_DB_PATH", "bodycam.sqlite3"))
    fetcher = fetcher or Fetcher(youtube_key=os.environ.get("YOUTUBE_API_KEY") or None)
    if poll_minutes is None:
        poll_minutes = int(os.environ.get("BODYCAM_POLL_MINUTES") or 60)
    if site is None:
        site = os.environ.get("BODYCAM_URL", "")
    site = site.rstrip("/")
    # Videos taken off the list by hand, by the name they have in their address.
    withheld = frozenset(os.environ.get("BODYCAM_HIDE", "").replace(",", " ").split())

    def read() -> Catalog:
        return Catalog(agencies, store, withheld)

    now_showing = [read()]

    def catalog() -> Catalog:
        return now_showing[0]

    def changed() -> None:
        now_showing[0] = read()

    def tell() -> int:
        return push.tell_followers(catalog(), store, site)

    def index() -> int | None:
        return indexnow.tell_engines(catalog(), store, site)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        # Uvicorn sets up its own logs only, so poll results would go unseen.
        logging.basicConfig(format="%(levelname)s:     %(message)s")
        logging.getLogger("bodycam").setLevel(logging.INFO)
        poller = Poller(agencies, fetcher, store, poll_minutes, site, changed, tell, index) if poll_minutes > 0 else None
        if poller:
            poller.start()
        yield
        if poller:
            poller.stop()

    app = FastAPI(title="Bodycam Map", version="0.2.0", lifespan=lifespan)
    app.add_middleware(GZipMiddleware, minimum_size=1000)

    @app.middleware("http")
    async def headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        # YouTube's player refuses to start for a page that does not say where it is.
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        if request.url.path.startswith("/static/") and "v" in request.query_params:
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response

    def base(request: Request) -> str:
        return site or str(request.base_url).rstrip("/")

    # What was asked for

    def where(asked: dict) -> dict:
        """The filters in an address, as the catalog takes them, or ValueError."""
        if asked["topic"] and asked["topic"] not in TOPICS:
            raise ValueError("Unknown type.")
        if asked["days"] and not asked["days"].isdecimal():
            raise ValueError("Unknown date range.")
        if asked["sort"] not in SORTS:
            raise ValueError("Unknown order.")
        filters = {"topic": asked["topic"], "sort": asked["sort"], "here": bool(asked["here"]), "unproven": bool(asked["unproven"]), "text": asked["q"]}
        if int(asked["days"] or 0):
            filters["since"] = stamp(datetime.now(timezone.utc) - timedelta(days=int(asked["days"])))
        if asked["agency"]:
            if asked["agency"] not in catalog().publishers:
                raise ValueError("Unknown agency.")
            filters["agency"] = asked["agency"]
        if asked["near"]:
            filters["near"] = _spot(asked["near"])
            if not filters["near"]:
                raise ValueError("Unknown position.")
        if asked["location"]:
            filters |= place_filter(asked["location"])
        return filters

    def place_filter(text: str) -> dict:
        if re.fullmatch(r"\d{5}", text):
            spot = locate_zip(text)
            if spot:
                return {"near": spot}
        places = catalog().places_named(text)
        if not places:
            raise ValueError(f"\u201c{text}\u201d is not a US city, state or ZIP code.")
        if len(places) == 1:
            return {"state": places[0].state, "city": places[0].city}
        return {"text": text}

    def where_or_400(asked: dict = Depends(_filters)) -> dict:
        try:
            return where(asked)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    def listing(
        request: Request, asked: dict, page: int, *, title: str, path: str, lead: str, about: str = ABOUT, status: int = 200,
        near: tuple[float, float] | None = None, found: list[Incident] | None = None, **more,
    ) -> HTMLResponse:
        """A page of results, whatever they are results for."""
        scope = more.setdefault("scope", {})
        kept = {k: v for k, v in asked.items() if v and k not in scope}
        if near:  # The words or the place stand for a spot on the map.
            more["instead"] = {"q": "", "location": ""}
            filters = {**where({**asked, **more["instead"]}), "near": near}
        else:
            filters = where({**asked, **scope})
        if found is None:
            found = catalog().find(**{**filters, "topic": ""})
        kinds = Counter(k for i in found for k in i.topics)
        if filters["topic"]:
            found = [i for i in found if filters["topic"] in i.topics]
        hidden = 0
        if not filters["unproven"] and "note" not in more and status == 200:
            hidden = len(catalog().find(**{**filters, "unproven": True})) - len(found)
        part = found[(page - 1) * PAGE_SIZE : page * PAGE_SIZE]
        kinds = dict(sorted(kinds.items(), key=lambda x: (x[0] != "known", -x[1])))
        it = Listing(title, path, kept, part, len(found), page, PAGE_SIZE, hidden, kinds, lead, near=filters.get("near"), **more)
        # Only the plain list of a place, an agency or the well-known cases is worth a search engine's while.
        cases = path == "/" and kept == {"topic": "known"}
        plain = (cases or not kept) and not (page > 1 or near or "note" in more) and bool(found)
        return HTMLResponse(pages.listing(it, Head(site=base(request), path=path + "?topic=known" * cases, about=about, index=plain)), status)

    def missing() -> HTMLResponse:
        return HTMLResponse(pages.message("Not found", "There is nothing at this address."), 404)

    def go(path: str, asked: dict, *drop: str, status: int = 302) -> RedirectResponse:
        kept = {k: v for k, v in asked.items() if v and k not in drop}
        return RedirectResponse(path + ("?" + urlencode(kept) if kept else ""), status)

    # Pages

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request, asked: dict = Depends(_filters), page: int = Query(1, ge=1, le=10000)):
        now = catalog()
        if asked["agency"]:
            return go(f"/agency/{asked['agency']}", asked, "agency")
        try:
            where({**asked, "location": ""})
        except ValueError as exc:
            nothing = dict.fromkeys(asked, "")
            return listing(request, nothing, 1, title="Search", path="/", status=400, lead="<h1>Search</h1>", note=f"<p>{pages.escape(str(exc))}</p>", found=[])
        # A place goes to its own page, with everything else that was asked for.
        for box in ("location", "q"):
            if spot := locate_zip(asked[box]):
                return listing(request, asked, page, title=f"Near {asked[box]}", path="/", box=asked[box], near=spot, lead=f"<h1>Closest to {asked[box]}</h1>")
            if asked[box] and len(places := now.places_named(asked[box])) == 1:
                if box == "q" and not now.find(state=places[0].state, city=places[0].city) and now.find(**{**where(asked), "topic": ""}):
                    break  # Many a surname is also a town that nothing is from.
                return go(places[0].path, asked, box)
        if asked["location"]:
            return go("/", {**asked, "q": f"{asked['location']} {asked['q']}".strip()}, "location")
        if asked["near"]:
            return listing(request, asked, page, title="Near you", path="/", lead="<h1>Closest to you</h1>")
        if asked["q"]:
            return search(request, asked, page)
        if asked["topic"] == "known":
            cases = now.find(**where(asked))
            about = f"Police body camera footage of {len(cases)} well-known cases, listed by name."
            return listing(request, asked, page, title="Well-known cases", path="/", lead=pages.cases_lead(cases), about=about)
        shown = [i for i in now.incidents if i.confirmed]
        lead = pages.home_lead(len(shown), sum(v["camera"] != "audio" for i in shown for v in i.videos), len({p for i in shown for p in i.publishers}))
        return listing(request, asked, page, title="Bodycam Map", path="/", lead=lead, after=pages.states(Counter(i.state for i in shown)))

    def search(request: Request, asked: dict, page: int) -> HTMLResponse:
        now, text = catalog(), asked["q"]
        lead = f"<h1>\u201c{pages.escape(text)}\u201d</h1>"
        settings = dict(title=text, path="/", lead=lead, box=text)
        filters = where(asked)
        places = now.places_named(text)
        links = ", ".join(pages._link(p.path, p.name) for p in places)
        if now.find(**{**filters, "topic": ""}):
            if len(places) == 1:
                settings["lead"] += f"\n<p>Looking for the town? {links}</p>"
            return listing(request, asked, page, **settings)
        if places:
            return listing(request, asked, page, **settings, found=[], note=f"<p>Which one? {links}</p>")
        filters.pop("text")
        close, words = now.nearly(text, **{**filters, "topic": ""})
        if close:
            only = " ".join(words)
            note = f"<p>Nothing has all of these words. These have \u201c{pages.escape(only)}\u201d.</p>"
            return listing(request, asked, page, **settings, found=close, note=note, instead={"q": only})
        note = "<p>Try a city, a ZIP code, an agency such as LAPD, or a word such as \u201cchase\u201d.</p>"
        return listing(request, asked, page, **settings, found=[], note=note)

    @app.get("/random")
    def surprise():
        import random

        choices = [i for i in catalog().incidents if i.confirmed and pages.player(i.lead)]
        return RedirectResponse(random.choice(choices).path if choices else "/", 302)

    @app.get("/v/{key}", response_class=HTMLResponse)
    @app.get("/v/{key}/{name}", response_class=HTMLResponse)
    def watch(request: Request, key: str, name: str = ""):
        found = catalog().by_key.get(key)
        if not found:
            return missing()
        i, v = found
        if request.url.path != i.path_to(v):
            return RedirectResponse(i.path_to(v), 301)
        now, more, shown = catalog(), [], {i.key}

        def on(x: Incident) -> int:
            return date.fromisoformat((x.happened or x.published)[:10]).toordinal()

        def add(title: str, href: str, some: list[Incident], size: int = 5) -> None:
            picked = [x for x in some if x.key not in shown][:size]
            shown.update(x.key for x in picked)
            more.append((title, href, picked))

        if i.located:
            add(f"More from {i.city}", i.place_path, now.find(state=i.state, city=i.city))
        if i.known_as:  # the ones closest in time
            add("More well-known cases", "/?topic=known", sorted(now.find(topic="known", here=True), key=lambda x: abs(on(x) - on(i))))
        for kind in i.topics[: not i.known_as]:
            add(f"More {TOPICS[kind].lower() if kind != 'dui' else 'DUI arrests'}", f"/?topic={kind}", now.find(topic=kind, here=True))
        return pages.watch(i, v, pages.watch_head(i, v, base(request)), more)

    @app.get("/agency/{name}", response_class=HTMLResponse)
    def agency(request: Request, name: str, asked: dict = Depends(_filters), page: int = Query(1, ge=1, le=10000)):
        now = catalog()
        p = now.publishers.get(name)
        if not p:
            return missing()
        town = next((a for a in p.agencies if not a.statewide), None)
        place = Place(town.state, town.city, (town.lat, town.lon)) if town else None
        return listing(
            request, asked, page, title=p.name, path=p.path, lead=pages.agency_lead(p, place), box=p.name, scope={"agency": p.slug},
            spot=place and place.at, follow=(f"agency/{p.slug}", p.name), after=pages.channel(p), about=f"Body camera footage published by {p.name}.",
        )

    @app.get("/saved", response_class=HTMLResponse)
    def saved(v: str = Query("", max_length=20000)):
        keys = [k for k in v.split(",") if k in catalog().by_key]
        found = list({(i := catalog().by_key[k][0]).key: i for k in keys}.values())
        return pages.saved(found, keys)

    @app.get("/report", response_class=HTMLResponse)
    def report(id: str = Query(max_length=40)):
        found = catalog().by_key.get(id)
        return pages.report(*found) if found else missing()

    @app.post("/report", response_class=HTMLResponse)
    def send_report(id: str = Form(max_length=40), reason: str = Form(max_length=20), note: str = Form("", max_length=5000)):
        found = catalog().by_key.get(id)
        if not found:
            return missing()
        i, v = found
        if reason not in pages.REASONS:
            return HTMLResponse(pages.report(i, v, "Choose what is wrong."), 400)
        now = datetime.now(timezone.utc)
        if store.reports_since(now - timedelta(hours=1)) >= 60:
            return HTMLResponse(pages.report(i, v, "Too many reports came in at once. Please try again in an hour."), 429)
        note = note.strip()[:1000]
        store.report(v["id"], reason, note, now)
        log.warning("report: %s for %s%s%s", reason, site, i.path_to(v), f": {' '.join(note.split())[:300]}" if note else "")
        return pages.message("Thank you", "Your report was sent.", (i.path_to(v), "Back to the video"))

    @app.get("/about", response_class=HTMLResponse)
    def about(request: Request):
        numbers = {"sources": len(agencies), "by_hand": sum(a.kind == "single" for a in agencies), "hidden": sum(not i.confirmed for i in catalog().incidents)}
        return pages.about(Head(site=base(request), path="/about", about="Where the footage comes from and what this site shows."), numbers)

    def status() -> list[dict]:
        polls, now = store.polls(), catalog()
        listed = Counter(source for i in now.incidents if i.confirmed for source in {v["agency_id"] for v in i.videos})
        return [
            {
                **{k: v for k, v in asdict(a).items() if k != "source"},
                "path": now.by_source[a.id].path,
                "incidents": listed[a.id],
                "checked_at": polls.get(a.id, {}).get("checked_at"),
                "error": polls.get(a.id, {}).get("error"),
            }
            for a in sorted(agencies, key=lambda a: (a.state, a.name))
        ]

    @app.get("/sources", response_class=HTMLResponse)
    def sources(request: Request):
        return pages.sources(status(), Head(site=base(request), path="/sources", about="Every channel and page this site reads."))

    # Addresses that earlier versions gave out

    @app.get("/release")
    def release(id: str = Query(max_length=300)):
        key = catalog().by_id.get(id)
        if not key:
            return missing()
        i, v = catalog().by_key[key]
        return RedirectResponse(i.path_to(v), 301)

    @app.get("/channel")
    def channel(id: str = Query(max_length=100)):
        p = catalog().by_source.get(id)
        return RedirectResponse(f"{p.path}#channel", 301) if p else missing()

    # For machines

    @app.get("/feed.xml")
    def feed(request: Request, filters: dict = Depends(where_or_400)):
        rss = ET.Element("rss", version="2.0")
        channel = ET.SubElement(rss, "channel")
        name = ", ".join(x for x in (filters.get("city"), filters.get("state")) if x)
        if filters.get("agency"):
            name = catalog().publishers[filters["agency"]].name
        for tag, text in (("title", f"Bodycam Map{f': {name}' if name else ''}"), ("link", base(request) + "/"), ("description", ABOUT)):
            ET.SubElement(channel, tag).text = text
        for i in catalog().find(**filters)[:50]:
            item = ET.SubElement(channel, "item")
            ET.SubElement(item, "title").text = f"{i.headline}, {i.where}"
            ET.SubElement(item, "link").text = base(request) + i.path
            ET.SubElement(item, "guid", isPermaLink="false").text = i.key
            if i.story:
                ET.SubElement(item, "description").text = i.story
            # When it was found: some sources give only the incident's date.
            found = datetime.fromisoformat(i.published if i.release["dated"] else i.first_seen)
            ET.SubElement(item, "pubDate").text = format_datetime(found)
        return Response(ET.tostring(rss, encoding="utf-8", xml_declaration=True), media_type="application/rss+xml")

    def facts(i: Incident) -> dict:
        return {
            "key": i.key, "url": i.path, "headline": i.headline, "agency": i.publisher.name, "city": i.city if i.located else None, "state": i.state,
            "lat": i.lat, "lon": i.lon, "happened": i.happened, "published": i.published, "topics": list(i.topics), "confirmed": i.confirmed, "story": i.story,
            "pages": [{"key": key_of(p["id"]), "title": p["title"], "url": p["url"]} for p in i.papers],
            "videos": [
                {
                    "id": v["id"], "key": v["key"], "label": v["label"], "camera": KINDS[v["camera"]], "title": v["title"], "url": v["url"], "youtube_id": v["youtube_id"], "proof": v["proof"], "plays": v["plays"],
                    "length": v["length"], "recorded": v["recorded"], "published": v["published"], "views": v["views"], "youtube_views": v["watched"],
                }
                for v in i.videos
            ],
        }

    @app.get("/api/incidents")
    def incidents(filters: dict = Depends(where_or_400), limit: int = Query(100, ge=1, le=500), offset: int = Query(0, ge=0)) -> dict:
        found = catalog().find(**filters)
        return {"total": len(found), "incidents": [facts(i) for i in found[offset : offset + limit]]}

    @app.get("/api/places")
    def places(filters: dict = Depends(where_or_400)) -> dict:
        now = catalog()
        spots: dict[str, dict] = {}
        for i in now.find(**filters):
            spot = spots.setdefault(i.place_path, {"name": i.where, "path": i.place_path, "lat": i.lat, "lon": i.lon, "incidents": 0})
            spot["incidents"] += 1
        quiet = []
        if not (filters["topic"] or filters["text"] or filters["here"] or filters.get("since") or filters.get("agency")):
            for a in agencies:
                place = Place(a.state, a.city)
                if not a.statewide and place.path not in spots and filters.get("state", a.state) == a.state and filters.get("city") in (None, "", a.city):
                    quiet.append({"name": place.name, "path": place.path, "lat": a.lat, "lon": a.lon})
        return {"places": sorted(spots.values(), key=lambda s: -s["incidents"]), "quiet": list({q["path"]: q for q in quiet}.values())}

    @app.get("/api/agencies")
    def list_agencies() -> dict:
        return {"agencies": status()}

    @app.post("/api/view")
    def view(id: str = Query(max_length=300)) -> dict:
        now = catalog()
        key = id if id in now.by_key else now.by_id.get(id)
        if not key:
            raise HTTPException(404, "Unknown video.")
        v = now.by_key[key][1]
        v["views"] = store.view(v["id"]) or v["views"]
        return {"views": v["views"]}

    @app.get("/api/push-key")
    def push_key() -> dict:
        return {"key": push.public_key(store)}

    @app.post("/api/follow")
    def follow(endpoint: str = Body(max_length=1000), key: str = Body(max_length=200), secret: str = Body(max_length=100), about: str = Body(max_length=150)) -> dict:
        if not push.known_service(endpoint) or not push.usable(key, secret):
            raise HTTPException(400, "This browser's notification address cannot be used.")
        if not follows(about):
            raise HTTPException(404, "Unknown place or agency.")
        if len(store.followed(endpoint)) >= 100:
            raise HTTPException(400, "That is as many as one browser can follow.")
        if store.follow_count() >= MOST_FOLLOWS:
            raise HTTPException(503, "No more can follow at the moment.")
        store.follow(endpoint, key, secret, about, datetime.now(timezone.utc))
        return {"following": store.followed(endpoint)}

    @app.post("/api/unfollow")
    def unfollow(endpoint: str = Body(max_length=1000), about: str = Body(max_length=150)) -> dict:
        store.unfollow(endpoint, about)
        return {"following": store.followed(endpoint)}

    def follows(about: str) -> bool:
        kind, _, rest = about.partition("/")
        if kind == "agency":
            return rest in catalog().publishers
        return catalog().place(kind, rest) is not None

    @app.get("/robots.txt", response_class=PlainTextResponse)
    def robots(request: Request):
        return f"User-agent: *\nDisallow: /api/\nDisallow: /report\nDisallow: /random\nDisallow: /saved\n\nSitemap: {base(request)}/sitemap.xml\n"

    @app.get("/{name}.txt", response_class=PlainTextResponse)
    def key_file(name: str):
        """Shows search engines that what they are told about this site comes from it."""
        return name if name == indexnow.key(store) else missing()

    @app.get("/sitemap.xml")
    def sitemap(request: Request):
        paths = {path: about[0].published[:10] for path, about in catalog().addresses().items()}
        root = ET.Element("urlset", xmlns="http://www.sitemaps.org/schemas/sitemap/0.9")
        for path, changed_on in [*paths.items(), ("/about", ""), ("/sources", "")]:
            url = ET.SubElement(root, "url")
            ET.SubElement(url, "loc").text = base(request) + path
            if changed_on:
                ET.SubElement(url, "lastmod").text = changed_on
        return Response(ET.tostring(root, encoding="utf-8", xml_declaration=True), media_type="application/xml")

    @app.get("/site.webmanifest")
    def manifest():
        icons = [{"src": pages._static(f"icon-{n}.png"), "sizes": f"{n}x{n}", "type": "image/png"} for n in (192, 512)]
        return Response(
            pages.json.dumps({"name": "Bodycam Map", "short_name": "Bodycam Map", "start_url": "/", "display": "standalone", "background_color": "#ffffff", "theme_color": "#ffffff", "icons": icons}),
            media_type="application/manifest+json",
        )

    @app.get("/sw.js")
    def service_worker():
        # At the top of the site, because a worker only serves what is below it.
        return FileResponse(pages.STATIC_DIR / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=str(pages.STATIC_DIR)), name="static")

    # Places come last: /tx and /tx/houston could be any other address.

    @app.get("/{state}", response_class=HTMLResponse)
    @app.get("/{state}/{city}", response_class=HTMLResponse)
    def place(request: Request, state: str, city: str = "", asked: dict = Depends(_filters), page: int = Query(1, ge=1, le=10000)):
        now = catalog()
        spot = now.place(state, city) or (now.unlisted(state, city) if city else None)
        if not spot:
            return missing()
        if request.url.path != spot.path:
            return go(spot.path, asked, status=301)
        lead = f"<h1>{pages.escape(spot.name)}</h1>"
        box = f"{spot.name} {asked['q']}".strip()
        more = {"title": spot.name, "path": spot.path, "box": box, "scope": {"location": spot.name}, "follow": (spot.path[1:], spot.city or spot.name)}
        about = f"Police body camera footage from {spot.name}, published by the agencies themselves."
        if not spot.city:
            lead += "\n" + pages.towns([x for x in now.places() if x[0].state == spot.state])
            return listing(request, asked, page, lead=lead, about=about, **more)
        here = now.agencies_in(spot)
        if here:
            lead += f"\n<p>{pages.agency_links(here)}</p>"
        more["spot"] = spot.at
        more["after"] = pages.nearby(now.nearby(spot)) if spot.at else ""
        everything = now.find(state=spot.state, city=spot.city, unproven=True)
        if not everything and spot.at:
            note = f"<p>No footage from {pages.escape(spot.name)} yet. These are the closest.</p>"
            return listing(request, asked, page, lead=lead, note=note, near=spot.at, **more)
        return listing(request, asked, page, lead=lead, about=about, **more)

    return app
