# Bodycam Map

A map and searchable list of US police body camera footage that public agencies
have already published, so nobody has to file a records request to find it.

```bash
pip install -r requirements.txt
./run-bodycam.sh        # http://127.0.0.1:8001
```

The first start reads every source's archive, which takes about a minute. After
that it checks for new releases every 30 minutes and keeps what it finds in
`bodycam.sqlite3`.

## Sources

Listed in `agencies.json`. Every source is run by a public agency. Channels that
re-cut, compile or narrate footage are not used.

| Source | What it holds |
| --- | --- |
| New York Attorney General | Footage from deaths investigated statewide |
| Metropolitan Police, DC | Community briefings by year, back to 2016 |
| Chicago COPA | Police shootings and serious use of force |

A source is one of these kinds:

- a reader in `sites.py`, for pages that need their own parser
- `rss`, for a feed
- `page`, for a page of video links
- `youtube`, for a channel the agency itself runs, given as its `@handle`

YouTube goes through its Data API and needs a free key. Its RSS feeds need none,
but YouTube's `robots.txt` disallows them.

## Settings

| Variable | Default | Purpose |
| --- | --- | --- |
| `YOUTUBE_API_KEY` | none | Needed for `youtube` sources |
| `BODYCAM_YOUTUBE` | `1` | `0` turns `youtube` sources off |
| `BODYCAM_POLL_MINUTES` | `30` | Time between checks; `0` never checks |
| `BODYCAM_DB_PATH` | `bodycam.sqlite3` | Where releases are kept |

## Limits

- Pins show the town, or the county when the town is not recognised. They are
  not the exact address.
- DC does not say when it posted a video, so those are dated by incident.
- Releases with only security camera or bystander video are left out.
- Chicago cases whose clips are labelled only "Video Clip" are left out too,
  because nothing says a police camera recorded them.
- `/feed.xml` is an RSS feed and takes the same filters as the page.

Town positions come from [GeoNames](https://www.geonames.org/) (CC BY 4.0).
Borders and counties come from the US Census via `us-atlas`.
