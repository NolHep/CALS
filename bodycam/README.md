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

Listed in `agencies.json`, 286 in all. Channels that re-cut, compile or narrate
footage are not used.

- 205 YouTube channels run by the agencies. Their newest 100 videos and any
  playlists of footage are read from YouTube's public playlist pages, and only
  incidents are kept. Each channel also has a page with an embedded player.
- 28 agency web pages that are checked for new releases: two attorneys general,
  Customs and Border Protection (five entries, by state) and 21 local agencies.
- 33 Internet Archive copies of city channels, read once a day. They hold videos
  the city may since have removed. A copy of a video already listed is not
  listed twice.
- 20 places that put out footage once, on a page of its own. These are listed by
  hand in `single_releases.json` and are not checked for more. Four of them are
  not agencies: two sets of court exhibits and two records-request releases.

A source is one of these kinds:

- a reader in `sites.py`, for pages that need their own parser
- `rss`, for a feed
- `page`, for a page of video links
- `youtube`, for a channel the agency itself runs, given as playlist IDs
- `internet_archive`, for a collection there, given by its name
- `single`, for releases in `single_releases.json`

Playlist pages are allowed by YouTube's `robots.txt`; its RSS feeds are not.
YouTube's terms separately restrict automated reading without its permission, so
weigh that before running this as a public service. Pages are read one at a time,
a second apart, and reading stops for six hours if YouTube turns one down. Setting
`YOUTUBE_API_KEY` uses YouTube's own Data API instead, which also gives exact
dates and older videos.

## What counts as body camera footage

A release is listed only when something shows that it has body camera footage.
Its page says which of these it was:

- the title or description says so
- the agency's own page says so
- a still from the video has a worn camera's stamp, such as `AXON BODY 3`, a
  Motorola `BWL7-` serial number or Utility's name and time
- a still has a caption such as "Body-worn camera: Officer Smith"
- the stills themselves show a body camera's view, such as the wearer's hands

Stamps from in-car cameras (`AXON FLEET`, Motorola `M500-`) do not count, nor do
stock sentences such as "Subscribe for more bodycam footage".

Everything else is kept but hidden until someone follows the "Show unconfirmed"
link, or adds `unproven=1` to an address. The map, `/feed.xml` and the API follow
the same rule. Unconfirmed does not mean there is no such footage: it is mostly
briefings where the stills show an officer talking, and videos on Vimeo, Google
Drive and Facebook, which are not looked into.

YouTube keeps three stills from inside each video. After every check, new videos
that nothing in writing vouches for have their stills read by
[RapidOCR](https://github.com/RapidAI/RapidOCR), in a separate process that needs
about 400 MB while it runs. YouTube can take days to make stills, so a video
without proof is looked at daily in its first week. The reader needs `libGL` and `glib`,
which `railpack.json` adds on Railway. Without them the site still runs, says so
in its log, and leaves new videos unconfirmed.

`checked.json` holds what was found for every release listed when this check was
added.

## View counts

Opening a release's page counts as one view, once a day per browser. The count is
of this site's visitors, not YouTube's. Only the number is stored: no addresses,
no cookies. Because nothing about visitors is kept, someone who set out to inflate
a count could.

## Settings

| Variable | Default | Purpose |
| --- | --- | --- |
| `YOUTUBE_API_KEY` | none | Reads YouTube through its API instead |
| `BODYCAM_POLL_MINUTES` | `60` | Time between checks; `0` never checks |
| `BODYCAM_DB_PATH` | `bodycam.sqlite3` | Where releases are kept |

## Limits

- Las Vegas's public records channel names most videos by case number only, so
  just the ones marked as shootings are listed. The rest play on its channel page.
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
