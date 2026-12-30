# Bodycam Map

A map and searchable list of US police body camera footage that public agencies
have already published, so nobody has to file a records request to find it.

```bash
pip install -r requirements.txt
./run-bodycam.sh        # http://127.0.0.1:8001
```

The first start reads every source's archive, which takes about six minutes. After
that it checks for new releases every hour and keeps what it finds in
`bodycam.sqlite3`.

## Sources

Listed in `agencies.json`. Every source is run by a public agency. Channels that
re-cut, compile or narrate footage are not used.

18 are agency web pages, read without a key:

- Statewide: New York and Maryland Attorneys General
- California: Los Angeles, San Diego, San José, Sacramento, Bakersfield
- Arizona: Mesa, Glendale, Tempe
- Elsewhere: Anchorage, Chicago, Colorado Springs, Denver, Jacksonville,
  Las Vegas, Minneapolis, Washington DC

The other 187 are YouTube channels run by the agencies. Their newest 100 videos
and any playlists of footage are read from YouTube's public playlist pages, and
only incidents are kept. Each channel also has a page with an embedded player.

A source is one of these kinds:

- a reader in `sites.py`, for pages that need their own parser
- `rss`, for a feed
- `page`, for a page of video links
- `youtube`, for a channel the agency itself runs, given as playlist IDs

Playlist pages are allowed by YouTube's `robots.txt`; its RSS feeds are not.
YouTube's terms separately restrict automated reading without its permission, so
weigh that before running this as a public service. Pages are read one at a time,
a second apart, and reading stops for six hours if YouTube turns one down. Setting
`YOUTUBE_API_KEY` uses YouTube's own Data API instead, which also gives exact
dates and older videos.

## Settings

| Variable | Default | Purpose |
| --- | --- | --- |
| `YOUTUBE_API_KEY` | none | Reads YouTube through its API instead |
| `BODYCAM_POLL_MINUTES` | `60` | Time between checks; `0` never checks |
| `BODYCAM_DB_PATH` | `bodycam.sqlite3` | Where releases are kept |

## Limits

- Pins show the town, or the county when the town is not recognised. They are
  not the exact address.
- Most pages do not say when a video was posted, so those are dated by incident.
- Many departments publish an edited briefing around the camera footage. Denver,
  Sacramento and Chicago post the recordings themselves.
- YouTube pages give ages such as "2 months ago", so those releases show a month
  or a year.
- Channel videos are chosen by title. One whose title does not mention a camera
  or a critical incident is missed unless it is in a footage playlist.
- Releases with only security camera or bystander video are left out.
- Chicago cases whose clips are labelled only "Video Clip" are left out too,
  because nothing says a police camera recorded them.
- `/feed.xml` is an RSS feed and takes the same filters as the page.

Town positions come from [GeoNames](https://www.geonames.org/) (CC BY 4.0).
Borders and counties come from the US Census via `us-atlas`.
