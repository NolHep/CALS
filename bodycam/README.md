# Bodycam Map

A map and searchable list of US police body camera footage that public agencies
have already published, so nobody has to file a records request to find it.

```bash
pip install -r requirements.txt
./run-bodycam.sh        # http://127.0.0.1:8001
```

The first start reads every source's archive, which takes about ten minutes. After
that it checks for new releases every hour and keeps what it finds in
`bodycam.sqlite3`.

## What it does

- Puts every video of one incident on one page: the briefing and each officer's
  camera, by name, with its length. Where an agency publishes them, car cameras,
  street cameras and 911 calls are there too, sorted by kind.
- Finds a place, a ZIP code, an agency (LAPD works) or words, in one box. Common
  words stand for each other, so "chase" finds a pursuit. When nothing has all of
  the words, it shows what has most of them and says so.
- Finds well-known cases by the person's name, even where the agency's title is
  only a case number or a date, and lists them all by name.
- Has a page for every state, town, county and agency with footage, and lists
  what is near a ZIP code or the visitor.
- Tells a visitor's browser when an agency or a place they follow has something
  new. There are no accounts and no email.
- Keeps a list of saved videos in the visitor's browser. The list's address can
  be sent to somebody else.

Every page works without script, except saving, sharing, following and the box
that searches a long list of cameras.

## Sources

Listed in `agencies.json`, 521 in all. Channels that re-cut, compile or narrate
footage are not used.

- 384 YouTube channels run by the agencies or their cities. Their newest 100
  videos and any playlists of footage are read from YouTube's public playlist
  pages every hour, and only incidents are kept. Each channel also has a page with
  an embedded player. What is older than that is in `found.json`, see below.
- 35 web pages that are checked for new releases: those of New York's and
  Maryland's attorneys general, Connecticut's inspector general, Delaware's
  Department of Justice and the Illinois State Police, who look into such cases in
  their state, of the district attorney of two Colorado counties, of Customs and
  Border Protection (five entries, by region), and of 24 local agencies. What the
  Orange County sheriff and most of the states' investigators show is unlisted on
  YouTube or not there at all, so their pages are the only way to it. Connecticut's
  reports and Colorado's letters are PDFs, and `pdf.py` reads them.
- 33 Internet Archive copies of city channels, read once a day. They hold videos
  the city may since have removed. A copy of a video already listed is not
  listed twice.
- 69 places whose releases are listed by hand in `single_releases.json` and are not
  checked for more, because they put out footage once, or because their sites do
  not let a program in, such as the New Jersey attorney general's with 65 releases.
  Six of them are not agencies: three sets of court exhibits, two records-request
  releases and what a senator's office was given. The file also holds releases
  that other sources in the list no longer show, videos that an agency shows on its
  own pages but keeps unlisted on YouTube, and the Orange County district
  attorney's 49 reports with video, which say more than their titles on YouTube.

Some release pages play the recordings themselves. For those of Chicago's
oversight office, the states' investigators in New York, Connecticut, Delaware and
Illinois, the Sacramento, San Francisco, Minneapolis, Colorado Springs and South Portland
police and Judicial Watch, `recordings.py` finds every player on the page, and
video files that the page plays itself, and works out from its title, or from what
the page says next to it, whose camera it was.
`recorded.json` holds the 6,977 that were found before the server did so itself, and
those of some pages that are listed by hand, such as Vallejo's, Raleigh's and Claremont's. A page is read when it
turns up, weekly for 60 days, and then every 60 days. Vimeo recordings that were
taken off it disappear here at the next reading. YouTube says itself when a video
is gone. A page that cannot be read is tried again after six hours.

The lists of the Maryland attorney general and the Los Angeles police give a day, a
place and a video, but not what happened. That stands in the announcement they link
to. From those, and from the release pages of the Sacramento and San Francisco
police, `accounts.py` takes the sentences that say what happened and leaves out what
every announcement says: whom to call, who investigates, when names are given out.
An announcement is read once, 20 in one check at most, and the incident's page links to it.
`accounts.json` holds what was read before the server did so itself, and what the
cards at the start of Illinois' videos say. Colorado's letters bring the
prosecutor's own summary of the facts, except for those that are only scans.

- New York, Chicago, San Francisco, Judicial Watch, Colorado Springs, South Portland
  and most of the pages that are listed by hand use Vimeo. Its `robots.txt` does not allow automated visits, so nothing is ever read from
  Vimeo: there are no lengths (except where the agency's page gives them) and no
  pictures, and only the visitor's browser finds out whether a video plays here.
  A line under the player links to the agency's page in case it does not.
- Sacramento uses YouTube playlists, of which YouTube shows 100 videos. Eight are
  longer, and those incidents say so.
- The National Park Service and the Illinois State Police have video files of their
  own, and they play from there.
- Colorado's letters link to videos in a document store that does not let them play
  anywhere else, so those incidents link to the letter.
- Chicago's calls and radio traffic are on SoundCloud and are not listed.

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
a second apart, and reading stops for six hours if YouTube turns one down. Three
empty pages in a row count as a no too, and stop it until the next hour. A restart
does not repeat what was checked within the last 36 minutes. Setting
`YOUTUBE_API_KEY` uses YouTube's own Data API instead, which also gives exact
dates and older videos.

## What counts as body camera footage

A release is listed only when something shows that it has body camera footage.
One of its recordings is enough, and one from a car or street camera is not. The
page says which of these it was:

- the title or description says so
- the agency's own page says so
- a still from the video has a worn camera's stamp, such as `AXON BODY 3`, a
  Motorola `BWL7-` serial number or Utility's name and time
- a still has a caption such as "Body-worn camera: Officer Smith"
- the stills themselves show a body camera's view, such as the wearer's hands
- a news report describes the footage in it. That is the case for a few well-known
  briefings whose stills only show the presenter. They were checked by hand, and
  their page links to the report

Stamps from in-car cameras (`AXON FLEET`, Motorola `M500-`) do not count, nor do
stock sentences such as "Subscribe for more bodycam footage", the hashtag
`#bodycam`, a title that names only a 911 call, or a slide that only mentions the
cameras.

Press conferences and statements are looked into like any other video, because
agencies play footage at some of them. The agency has to say that footage is played
or released there, or a still has to show it. "Discusses the release of body camera
footage" is not enough. A mayor's or a weekly briefing is left out even then,
because it is not about an incident.

What a person saw to be something else, such as a tribute film or a talk about
cameras, is listed by hand under "not_footage" in `found.json` and taken out for
good.

Everything else is kept but hidden until someone follows the "Show unconfirmed"
link, or adds `unproven=1` to an address. The map, `/feed.xml` and the API follow
the same rule. Unconfirmed does not mean there is no such footage: it is mostly
briefings where the stills show an officer talking, and videos in Google Drive and
on Facebook, which are not looked into.

YouTube keeps three stills from inside each video. After every check, new videos
that nothing in writing vouches for have their stills read by
[RapidOCR](https://github.com/RapidAI/RapidOCR), in a separate process that needs
about 400 MB while it runs. That goes for every new upload of a channel, because
agencies post many arrests and rescues without a word about the camera. One whose
title does not say what it is gets listed when a camera's stamp is found, and is
dropped when all three stills show none. YouTube can take days to make stills, so a
video without proof is looked at daily in its first week. Reading stops after
twenty minutes, so that the next check is not late, and goes on after it. Where an
agency has the video as a file, a frame every few seconds is read out of that
instead. The reader needs `libGL` and `glib`, which `railpack.json` adds on Railway. Without
them the site still runs, says so in its log, and leaves new videos unconfirmed.

`checked.json` holds what was found for every release listed when this check was
added, and what was found by hand for releases that a source brings only later, such
as the news reports that describe each of Colorado Springs' briefings.

### Older videos

YouTube's pages show a channel's newest 100 videos. What came before was collected
once, by searching each channel for five words such as "critical incident" and
about 40 where that turned up a lot, and put through the same check. `found.json`
holds the result: what is footage, and under "nothing" what was looked into in
vain, so that the server does not do it again. It is not complete. A channel's
search gives at most 30 videos for a word, five channels have no search, and a
stamp has to be readable in one of three stills. Where an agency numbers the
recordings of a case, every number that was missing was searched for as well.

## Incidents

Videos are put together only on something the agency said: a playlist for one
incident, a case number, or the same date with nothing in the titles that tells
the two apart. Two cameras of one agency that ran within half an hour of each
other also count as one incident, and so do the videos of a well-known case that
have one name and one day, and two copies of one video. When a prosecutor or
inspector general names the force whose shooting it looks into, its footage and what
that force published about its only such incident of the day are shown together, and
listed under both. The rules are in `incidents.py`. What two agencies published
about one incident without saying so is joined in `names.json`.

A page shows what is known and no more:

- **The headline** is the title that says the most, without what the page shows
  elsewhere: the date, the agency, the camera, the case number. Where the title is
  only the name of a series, it is the first sentence of the agency's text. Where
  neither says what happened, `names.json` can give a headline written by hand,
  with a link to the report it was taken from.
- **The name** of a well-known case comes from `names.json`, which gives an official
  document for each, unless the agency says the name itself. Nobody else is named
  unless the agency's title does it. A case counts as well known when it was in the
  news across the country. That is a judgment made by hand. Entries without a name
  only give another agency's video of the same incident, a headline, whose camera it
  was, or a day that the agency or a news report told somewhere else, to which the
  incident's page links. A few headlines are marked as well known too: events that
  were in the news across the country and are remembered by what happened.
- **Happened** is the day the agency gives. A date in the title of a YouTube video
  can be the day of its release, so the clock of a worn camera counts more when it
  is two days earlier or more than two days later. One day earlier is mostly a night
  across midnight: then it counts only if the text names its date or weekday and
  not the other ("late Wednesday night"). Where nothing is written, it is the day on the
  clock, or on the video's title card. One digit that the reader mistook for a
  look-alike is put right when that gives the agency's day.
- **Released** is a month or a year when YouTube's pages give nothing better.
- **The kind** comes from the title. Agencies that call everything a "critical
  incident" often name it on the video's title card or in the text below the
  video, so those are read as well.
- **The place** is the town that a county's or a state's agency names, in words or
  on the title card. Without one it is the county.
- **The summary** is taken from the agency's own text. Birth dates are left out.
  YouTube can refuse a server the page of a video, where that text stands. For a
  video without one the site then searches the agency's channel for the video's
  title, up to 20 times after a check, because that page shows how each text begins:
  about 150 letters, and a link to the rest. A new video is looked for daily for a
  week. Words that stand under every video of a channel are left out.
- **The picture** in a list is the agency's. Where that is only a logo or a title, a
  still with a camera's stamp stands in for it, but not when the text tells of
  somebody hurt or of a child, when it tells nothing, or when YouTube shows the
  video to adults only. Those stills can show anything.

About half of the newest videos do not play on other sites, mostly because YouTube
limits them to adults who are signed in. The site asks YouTube's player about 60
videos after every check, so each one comes up again every few days. A video that
does not play here says why and links to YouTube.

`read.json` holds what was read about each video before the server did so itself.

## Following

"Follow" uses [Web Push](https://www.rfc-editor.org/rfc/rfc8030): the browser gives
out an address at its maker's push service, and messages to it are encrypted so
that only that browser can read them. The address is kept until the visitor stops
following or the browser is gone. The site makes its own key on first use and
keeps it in the database, so a lost database loses the followers. Nothing is sent
unless `BODYCAM_URL` is set, because a message has to link somewhere.

On an iPhone or iPad this only works once the site is on the Home Screen.

## Search engines

`/sitemap.xml` lists every page with footage. After each check the server also tells
the search engines that take part in [IndexNow](https://www.indexnow.org), such as
Bing and Yandex, which pages are new, read differently or are gone: all of them the
first time, only the changes after that. This needs no account. The site makes a key
on first use, keeps it in the database and shows it at its own address, which proves
that the message comes from it. The first message has a single address: until an
engine has looked at a new key, it answers 403, and the server asks again after the
next check. Nothing is sent unless `BODYCAM_URL` begins with `https://`. When the
engines turn a message down for another reason, they are left alone for a day.
Google does not take part and finds pages through the sitemap.

## Reports

"Report a problem" under a video stores what was sent in the `reports` table and
writes one line to the log that starts with `report:`. Somebody has to read them.
Putting a video's key, the part of its address after `/v/`, in `BODYCAM_HIDE` takes
it off the site. To take off everything from one release page, use the page's own
key, which the API gives under `pages`. At most 60 reports an hour are taken.

## View counts

Opening a release's page counts as one view, once a day per browser. The count is
of this site's visitors, not YouTube's. Only the number is stored: no addresses,
no cookies. Because nothing about visitors is kept, someone who set out to inflate
a count could.

`run-bodycam.sh` switches off the web server's log of requests, because their
addresses hold what people searched for and roughly where they are. The company
that hosts the site may keep a log of its own. The About page says for how long
Railway does, so change it when hosting elsewhere.

## Settings

| Variable | Default | Purpose |
| --- | --- | --- |
| `BODYCAM_URL` | none | The site's own address, such as `https://example.org`. Needed for following, link previews, for asking YouTube what plays here and for telling search engines |
| `BODYCAM_HIDE` | none | Keys of videos to leave out, separated by commas |
| `YOUTUBE_API_KEY` | none | Reads YouTube through its API instead |
| `BODYCAM_POLL_MINUTES` | `60` | Time between checks; `0` never checks |
| `BODYCAM_DB_PATH` | `bodycam.sqlite3` | Where releases are kept |

## For other programs

- `/api/incidents` lists incidents with their videos. It takes `q`, `location`,
  `agency`, `topic`, `days`, `sort`, `near`, `here`, `unproven`, `limit` (up to 500)
  and `offset`.
- `/api/places` counts them by town, and `/api/agencies` lists the sources and
  when each was last checked.
- `/feed.xml` is an RSS feed and takes the same filters.
- `/docs` describes all of it.

## Limits

- Pins show the town, or the county when the town is not named. They are not the
  exact address.
- Most agencies' own pages do not say when a video was posted, so those are dated
  by incident.
- Many departments publish an edited briefing around the camera footage. Denver,
  Sacramento and Chicago post the recordings themselves.
- A video that says nothing about itself is found by a camera's stamp in one of
  three stills. Without a readable one it is missed.
- Recordings that are linked only in the text under another video are missed, because
  YouTube refuses the server that text. Denver publishes this way. The recordings of its
  cases of October 23 and November 28, 2026 are in `single_releases.json`.
- Old YouTube videos are often dated by year only.
- Releases with only security camera or bystander video are left out.
- Chicago cases whose clips are labelled only "Video Clip" are left out too,
  because nothing says a police camera recorded them.
- A few titles do not say which camera it was. Those recordings are listed under
  "Other recordings", or as body cameras when a camera's stamp is in the picture.
- A county agency's incident counts for its county, but one from a state agency
  counts only for the town, because nothing says which county a town is in.

Town positions come from [GeoNames](https://www.geonames.org/) (CC BY 4.0).
Borders and counties come from the US Census via `us-atlas`. ZIP code positions in
`zips.txt` are Census data too, taken from the npm package
[`us-zips`](https://www.npmjs.com/package/us-zips) 2022.9.1 (MIT).
