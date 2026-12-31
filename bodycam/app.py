"""The map's web server."""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from dataclasses import asdict
from datetime import datetime
from email.utils import format_datetime
from pathlib import Path
from xml.etree import ElementTree as ET

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from cals.geo import UnknownLocation, resolve_location

from . import pages
from .classify import TOPICS
from .feeds import Fetcher
from .places import has_city, states_with
from .poller import Poller
from .registry import Agency, load
from .store import Store

STATIC_DIR = Path(__file__).with_name("static")
PAGE_SIZE = 100


def _filters(
    location: str = Query("", max_length=80, description="ZIP, state, city, or 'City, ST'"),
    q: str = Query("", max_length=200, description="Words in the title or description"),
    topic: str = Query("", max_length=20),
    days: str = Query("365", max_length=5, description="0 for all time"),
    unproven: str = Query("", max_length=1, description="1 to include releases not confirmed as body camera footage"),
) -> dict:
    return {"location": location.strip(), "q": q.strip(), "topic": topic, "days": days, "unproven": unproven}


def create_app(
    agencies: list[Agency] | None = None,
    store: Store | None = None,
    fetcher: Fetcher | None = None,
    poll_minutes: int | None = None,
) -> FastAPI:
    if agencies is None:
        agencies = load()
    by_id = {a.id: a for a in agencies}
    channels = [a for a in agencies if a.kind == "youtube"]
    store = store or Store(os.environ.get("BODYCAM_DB_PATH", "bodycam.sqlite3"))
    fetcher = fetcher or Fetcher(youtube_key=os.environ.get("YOUTUBE_API_KEY") or None)
    if poll_minutes is None:
        poll_minutes = int(os.environ.get("BODYCAM_POLL_MINUTES") or 60)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        # Uvicorn sets up its own logs only, so poll results would go unseen.
        logging.basicConfig(format="%(levelname)s:     %(message)s")
        logging.getLogger("bodycam").setLevel(logging.INFO)
        poller = Poller(agencies, fetcher, store, poll_minutes) if poll_minutes > 0 else None
        if poller:
            poller.start()
        yield
        if poller:
            poller.stop()

    app = FastAPI(title="Bodycam Map", version="0.1.0", lifespan=lifespan)

    def resolve(query: dict) -> dict:
        """Turn what a person typed into store filters, or raise ValueError."""
        if query["topic"] and query["topic"] not in TOPICS:
            raise ValueError("Unknown type.")
        if not query["days"].isdecimal():
            raise ValueError("Unknown date range.")
        chosen, city, place = agencies, "", query["location"]
        if place:
            name, _, state = (part.strip() for part in place.partition(","))
            try:
                region = resolve_location(place, "US").region
            except UnknownLocation:
                # Not a state or ZIP, so read it as "City" or "City, ST".
                city = name
                states = {state.upper()} if state else states_with(city)
                if not any(has_city(s, city) for s in states):
                    raise ValueError(f"“{place}” is not a US city, state or ZIP code.") from None
            else:
                states = {region}
            chosen = [a for a in agencies if a.state in states]
        return {
            "agency_ids": [a.id for a in chosen],
            "city": city,
            "text": query["q"],
            "topic": query["topic"],
            "days": int(query["days"]) or None,
            "unproven": query["unproven"] == "1",
        }

    def resolve_or_400(query: dict = Depends(_filters)) -> dict:
        try:
            return resolve(query)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    def channels_in(filters: dict) -> list[Agency]:
        city = filters["city"].lower()
        return [a for a in channels if a.id in filters["agency_ids"] and city in ("", a.city.lower())]

    def label(row: dict) -> dict:
        a = by_id[row["agency_id"]]
        return {**row, "agency": a.name, "state": a.state}

    def status() -> list[dict]:
        polls = store.polls()
        return [
            {
                **{k: v for k, v in asdict(a).items() if k != "source"},
                "checked_at": polls.get(a.id, {}).get("checked_at"),
                "error": polls.get(a.id, {}).get("error"),
            }
            for a in sorted(agencies, key=lambda a: (a.state, a.name))
        ]

    @app.get("/", response_class=HTMLResponse)
    def index(query: dict = Depends(_filters), page: int = Query(1, ge=1, le=10000)):
        try:
            filters = resolve(query)
        except ValueError as exc:
            return HTMLResponse(pages.index(query, [], 0, 1, PAGE_SIZE, str(exc)), 400)
        total = store.count(**filters)
        rows = store.search(**filters, limit=PAGE_SIZE, offset=(page - 1) * PAGE_SIZE)
        hidden = 0 if filters["unproven"] else store.count(**{**filters, "unproven": True}) - total
        nearby = channels_in(filters) if query["location"] else []
        return pages.index(query, [label(r) for r in rows], total, page, PAGE_SIZE, channels=nearby, hidden=hidden)

    @app.get("/release", response_class=HTMLResponse)
    def release(id: str = Query(max_length=300)):
        row = store.get(id)
        if row is None or row["agency_id"] not in by_id:
            return HTMLResponse(pages.missing(), 404)
        return pages.release(label(row))

    @app.get("/channel", response_class=HTMLResponse)
    def channel(id: str = Query(max_length=100)):
        a = by_id.get(id)
        if a is None or a.kind != "youtube":
            return HTMLResponse(pages.missing(), 404)
        return pages.channel(a)

    @app.get("/sources", response_class=HTMLResponse)
    def sources():
        return pages.sources(status())

    @app.get("/feed.xml")
    def feed(request: Request, filters: dict = Depends(resolve_or_400)):
        rss = ET.Element("rss", version="2.0")
        channel = ET.SubElement(rss, "channel")
        for tag, text in (
            ("title", "Bodycam Map"),
            ("link", str(request.base_url)),
            ("description", "Body camera footage published by police and oversight agencies"),
        ):
            ET.SubElement(channel, tag).text = text
        for v in store.search(**filters, limit=50):
            item = ET.SubElement(channel, "item")
            ET.SubElement(item, "title").text = v["title"]
            ET.SubElement(item, "link").text = v["url"]
            ET.SubElement(item, "guid", isPermaLink="false").text = v["id"]
            # When it was found: some sources give only the incident's date.
            found = datetime.fromisoformat(v["published"] if v["dated"] else v["first_seen"])
            ET.SubElement(item, "pubDate").text = format_datetime(found)
        return Response(ET.tostring(rss, encoding="utf-8", xml_declaration=True), media_type="application/rss+xml")

    @app.get("/api/videos")
    def videos(
        filters: dict = Depends(resolve_or_400),
        limit: int = Query(200, ge=1, le=500),
        offset: int = Query(0, ge=0),
    ) -> dict:
        return {"videos": [label(r) for r in store.search(**filters, limit=limit, offset=offset)]}

    @app.get("/api/places")
    def places(filters: dict = Depends(resolve_or_400)) -> dict:
        spots = {(a.city, a.state): {"city": a.city, "state": a.state, "lat": a.lat, "lon": a.lon} for a in channels_in(filters)}
        return {"places": [label(p) for p in store.places(**filters)], "channels": list(spots.values())}

    @app.post("/api/view")
    def view(id: str = Query(max_length=300)) -> dict:
        views = store.view(id)
        if views is None:
            raise HTTPException(404, "Unknown release.")
        return {"views": views}

    @app.get("/api/agencies")
    def list_agencies() -> dict:
        return {"agencies": status()}

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
    return app
