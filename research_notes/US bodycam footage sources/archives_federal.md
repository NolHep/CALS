# Cross-cutting US body-worn camera sources: portals, archives, datasets, federal, courts

How to read this file. Checked 2026-12-30. "Opened" means the page itself was fetched. "Search index" means the content was seen only through web-search results for that site, because this session's network settings refuse most hosts. Only four sources were opened: Chicago COPA, the Washington Post dataset, the OpenPoliceData table and the EgoPolice README. The network refusal says nothing about whether the sites themselves allow automated access. The one site that itself returned a 403 was MuckRock.

## Which public-records portals expose video files already released to others?

### Takeaway
No portal was found that works as a browsable bodycam library. There are isolated released requests, and the clearest is a 2020 La Crosse, Wisconsin request that lists a downloadable mp4. None of these downloads was tested.

### Cited Findings
- La Crosse, WI police (GovQA): archived request R020033-071720 for body cam footage, status Partial Release, closed 7/17/2020, lists an mp4 and a PDF (search index) — [La Crosse Open Records Center](https://lacrossewipd.mycusthelp.com/WEBAPP/_rs/RequestArchiveDetails.aspx?rid=20033&view=1). The indexed URL carried a session token, removed here, so this form of the link is untested.
- Vallejo, CA (NextRequest): the city said it released a video presentation and raw footage of a January 6, 2019 shooting (search index) — [Request 19-395](https://vallejo.nextrequest.com/requests/19-395). In a later request the city said all digital media is exempt from disclosure — [Request 26-2129](https://vallejo.nextrequest.com/requests/26-2129)
- San Diego, CA (NextRequest): a request for body and dash camera footage from an October 2021 encounter is marked as having all responsive documents released (search index) — [Request 26-12927](https://sandiego.nextrequest.com/requests/26-12927)
- Austin, TX (NextRequest): a request for in-car and body camera footage lists a released document (search index) — [Request 25-211](https://aptx.nextrequest.com/requests/25-211)
- Portals that list requests, but where no public video was seen (search index): [Providence](https://providenceri.nextrequest.com/requests), [Oakland](https://oaklandca.nextrequest.com/requests), ["ocso-fl" sheriff portal](https://ocso-fl.nextrequest.com/requests), [Daytona Beach JustFOIA](https://daytonabeachfl.justfoia.com/publicportal), [Alaska DPS JustFOIA](https://dpsalaska.justfoia.com/publicportal/home/search)

### Inferences
- NextRequest and GovQA archives are worth sampling request by request, but they are not efficient monitoring sources.
- A "released" status does not prove the public can open the file, because agencies can release to the requester only.

### Gaps
- No file on any portal was opened or downloaded. These hosts were not reachable from this session.
- Portal terms on automated use were not read.

## Which records archives hold footage?

### Takeaway
Chicago's COPA case portal is the best single archive found and the only one fully checked here. Several state attorneys general run statewide equivalents. The well-known police-misconduct databases hold documents, not video.

### Cited Findings
- COPA, Chicago's civilian oversight agency, posts all media in its possession for cases under the city's Video Release Policy (opened) — [COPA Case Portal](https://www.chicagocopa.org/data-cases/case-portal/)
- Count made for these notes from all 105 listing pages: 3,084 cases, of which 302 have a Transparency Release Date. By year: 131 in 2016, 19 in 2024, 12 in 2025, 9 in 2026 (opened) — [COPA Case Portal](https://www.chicagocopa.org/data-cases/case-portal/)
- In a sample of 40 of those 302 cases, 36 embedded Vimeo video. The four without were from 2016 and 2017 (opened) — [COPA Case Portal](https://www.chicagocopa.org/data-cases/case-portal/)
- Most recent video release: December 3, 2026, log 2026-0005159, with 26 Vimeo videos including BWC 1 to BWC 16, plus 911 audio on SoundCloud (opened) — [Log 2026-0005159](https://www.chicagocopa.org/case/2026-0005159/)
- COPA has a working RSS feed of cases (opened) — [RSS](https://www.chicagocopa.org/feed/?post_type=case), and a JSON API (opened) — [WordPress REST](https://www.chicagocopa.org/wp-json/wp/v2/case)
- COPA's robots.txt disallows only /wp-admin/ (opened) — [robots.txt](https://www.chicagocopa.org/robots.txt). The page footer says "All Rights Reserved".
- COPA policy is release within 60 days of the incident, with one possible 30-day extension (opened) — [COPA FAQs](https://www.chicagocopa.org/faqs/)
- New York Attorney General: a statewide table of deaths by name, agency and county, with a "Video footage" link on some rows (search index) — [OSI footage](https://ag.ny.gov/office-special-investigation/footage). Latest release reported December 28, 2026 (search index) — [EIN Presswire](https://www.einnews.com/pr_news/965368598/attorney-general-james-releases-footage-from-investigation-into-death-of-omatoyo-neverson)
- New Jersey Attorney General: a December 21, 2026 release links recordings on Box (search index) — [Millville release](https://www.njoag.gov/update-ags-office-police-body-worn-camera-footage-from-ongoing-investigation-of-fatal-police-involved-shooting-in-millville-n-j/); tag archive at [njoag.gov](https://www.njoag.gov/tag/fatal-police-involved-shooting/)
- Maryland Attorney General: per-incident releases, newest found for an August 25, 2026 incident (search index) — [Brandywine release](https://oag.maryland.gov/News/pages/Body-Worn-Camera-and-Dashboard-Camera-Footage-from-Fatal-Police-Involved-Collision-in-Brandywine-Released.aspx)
- Illinois State Police: a statewide video archive covering its own and other agencies' critical incidents, newest incident seen May 10, 2026 (search index) — [ISP Videos](https://ispvideos.illinois.gov/officer-involved-critical-incidents.html)
- Connecticut Inspector General: PDF reports link to body-camera clips, newest found dated December 19, 2025 (search index) — [OIG](https://portal.ct.gov/dcj/content/office-of-inspector-general)
- New Hampshire Attorney General: officer bodycam videos with transcripts for a May 2023 shooting (search index) — [Manchester page](https://www.doj.nh.gov/resources/multimedia/manchester-officer-involved-shooting-may-26-2023)
- Internet Archive: a 48.4 GB user upload described as footage American Fork PD released on its public Dropbox (search index) — [item](https://archive.org/details/american-fork-pd-unredacted-body-dashcam-6-3-26-220-pm)
- Internet Archive: scattered mirrors from city TV channels, for example [Worcester](https://archive.org/details/worma-Body-Worn_Camera_Footage_-_W._Duffy_2), [Farmington Hills](https://archive.org/details/cig_0736-Police_videos_of_Body_Worn_Camera_001), [Gaithersburg](https://archive.org/details/Gaithersburg_Police_Department_Body-Worn_Camera_Footage_from_April_14_2021) (search index)
- MuckRock returned HTTP 403 to an automated request, so it was left alone. In the search index, completed requests point to agency portals, for example [Phoenix](https://muckrock.com/foi/phoenix-94/request-for-body-cam-footage-of-incident-sergio-nino-182312) and [Las Vegas](https://muckrock.com/foi/las-vegas-317/request-for-body-cam-footage-of-incident-charles-snowden-dui-arrest-182487)
- Police Records Access Project (California): the public database excludes audio and video — [Bellingcat toolkit](https://bellingcat.gitbook.io/toolkit/more/all-tools/police-records-access-project); a January 2026 article says the project's underlying records include bodycam video — [Current](https://current.org/2026/01/how-ai-assisted-workflows-are-unlocking-california-police-records/)

### Inferences
- COPA plus the New York, New Jersey, Maryland and Illinois statewide pages look like the strongest incident-organised additions to a feed. Only COPA's feed was tested.

### Gaps
- Checked by search, no footage found: Citizens Police Data Project / Invisible Institute (complaint and misconduct records) — [police data](https://invisible.institute/police-data). Their terms page was not read.
- DocumentCloud: no evidence that it hosts video. A third-party instance says uploads are converted to PDF — [Hawaii help page](https://digitalarchives.hawaii.gov:8443/help/uploading)
- Internet Archive was not searched through its own API, so the number of bodycam items there is unknown.

## Which incident datasets link to footage, and by what field?

### Takeaway
Only one dataset was found with dedicated video-link columns: Jacksonville Sheriff's Office. The big national databases flag that footage exists but carry no video URL.

### Cited Findings
- Jacksonville Sheriff's Office open data: columns headed "Video Links / Community Briefing(s)" and "Video Links / Critical Incident Briefing(s)" (search index) — [JSO OIS](https://opendata.jaxsheriff.org/OIS). The page says earlier briefings were removed because of Marsy's Law — [JSO OIS, page 9](https://opendata.jaxsheriff.org/OIS?ctl00_ctl00_ctl00_M_C_MainContent_MainContent_rgMainDataChangePage=9). Newest briefing found covers October 11, 2026 — [JSO news](https://www.jaxsheriff.org/News/20261011-CIB.aspx)
- Mapping Police Violence: `incident_footage` (formerly `wapo_body_cam`) was amended in a July 13, 2026 update, and `incident_footage_public_release` is listed as a new field (search index) — [Methodology](https://mappingpoliceviolence.org/methodology). The second field says whether footage is publicly available — [Methodology PDF](https://mappingpoliceviolence.org/files/MappingPoliceViolence_Methodology.pdf). `news_urls` holds article or report links, not video links.
- Washington Post Fatal Force: `body_camera` is true/false, with no URL field. The last record is dated December 31, 2024, and tracking covers 2015 to 2024 only. Licence is CC BY-NC-SA 4.0 (opened) — [GitHub](https://github.com/washingtonpost/data-police-shootings)
- OpenPoliceData's table of about 1,750 datasets has one body-worn camera match, San Diego complaint records (opened) — [opd-data](https://github.com/openpolicedata/opd-data)
- EgoPolice (Princeton): over 180 hours of public bodycam, distributed as `video_id, video URL, start second, end second`. Access needs a request form, and the authors do not host the raw files (opened) — [GitHub README](https://github.com/princetonvisualai/EgoPolice)
- EgoPolice sources are COPA, Pasadena, Dallas, DC, Los Angeles and San Antonio police, and two news networks (search index) — [arXiv 2607.06468](https://arxiv.org/abs/2607.06468)
- AP / FRONTLINE "Lethal Restraint": 1,036 deaths in a searchable database, and reporters gathered hundreds of hours of bodycam (search index) — [FRONTLINE](https://www.pbs.org/wgbh/frontline/documentary/documenting-police-use-of-force)
- ProPublica reviewed 101 deaths from June 2022 and found footage released for 33 — [ProPublica](https://www.propublica.org/article/body-camera-videos-police-killings-remain-hidden-from-public)

### Inferences
- Filtering Mapping Police Violence on `incident_footage_public_release` should give a list of incidents with public video, though each link would still have to be found.

### Gaps
- The Socrata, ArcGIS and CKAN catalogues could not be queried by column name, so other city datasets with a video field may exist.
- Not confirmed whether Lethal Restraint case pages play or link the video, or whether ProPublica published per-incident links.
- Fatal Encounters: nothing found on its current status or any video field.

## Which federal agencies post footage?

### Takeaway
The Interior Department's agencies (Park Police, Park Service, Bureau of Indian Affairs) publish incident footage. CBP's page exists but looks paused since August 2025. No proactive release page was found for FBI, ATF, DEA, US Marshals, Secret Service or Capitol Police.

### Cited Findings
- US Park Police: community briefing video released December 4, 2026 for a November 15, 2026 incident (search index) — [NPS](https://www.nps.gov/subjects/uspp/community-briefing-video-nov-15-2026.htm). WJLA reported about 20 seconds of bodycam in a roughly four-minute video — [WJLA](https://wjla.com/news/local/questions-remain-after-us-park-police-release-20-seconds-of-video-from-deadly-shooting)
- National Park Service says critical-incident footage is released within 30 days (search index) — [What We Do](https://www.nps.gov/orgs/1863/whatwedo.htm). Its FOIA page lists the Park Police releases — [Frequently Requested Documents](https://www.nps.gov/aboutus/foia/foia-frd.htm)
- Individual park releases (search index): [Yellowstone, July 2024](https://www.nps.gov/yell/learn/news/24035-yellowstone-releases-body-worn-camera-footage-from-july-2024-ois.htm), [Glen Canyon, May 2025](https://www.nps.gov/glca/learn/news/2025-glca-video-footage.htm), [Hawaii Volcanoes, March 2025](https://www.nps.gov/havo/learn/news/20250403-nr-hawaii-volcanoes-releases-body-worn-camera-footage-from-march-2025-ois.htm), [Ozark, March 2025](https://nps.gov/ozar/learn/news/ozar-body-worn-camera-footage-march-2025-traffic-stop.htm)
- Bureau of Indian Affairs (search index): [Mescalero, May 2025](https://www.bia.gov/regional-offices/southwest/mescalero-agency/OIS525), [Lower Brule, July 2025](https://www.bia.gov/regional-offices/great-plains/south-dakota/lower-brule-agency/cbv_july25), [Turtle Mountain, December 2024](https://www.bia.gov/regional-offices/great-plains/north-dakota/turtle-mountain-agency/camera-footage), [Standing Rock, June 2023](https://www.bia.gov/regional-offices/great-plains/north-dakota/standing-rock-agency/BIA-releases-vehicle-mounted-camera-footage-June2023). Several are vehicle-mounted camera footage.
- CBP: a table of incidents with statement and video, some rows without video (search index) — [CBP releases](https://www.cbp.gov/newsroom/accountability-and-transparency/body-worn-camera-video-releases). Videos sit on DVIDS, whose feature page lists 14 items — [DVIDS](https://www.dvidshub.net/feature/CBPbodyworncamera)
- Newest CBP bodycam video found was posted August 1, 2025 (search index) — [Yuma video](https://www.dvidshub.net/video/972356/use-force-incident-yuma-az-january-22-2025-body-worn-camera-video-release). KJZZ reported in April 2026 that the initiative had not been updated in almost a year — [KJZZ](https://www.kjzz.org/fronteras-desk/2026-04-13/border-patrol-body-cameras-are-a-central-issue-in-congress-now-what-happened-to-past-efforts)
- ICE: one FOIA library entry with video of a January 2025 raid in Cheektowaga, NY (search index) — [2025-ICFO-17249](https://www.ice.gov/node/69899). ICE policy is to release incident video when it judges that to be in the agency's best interests — [AP via WPTF](https://www.wptf.com/2026/08/07/ice-will-release-body-camera-video-only-when-seen-in-the-agencys-best-interests-policy-says/)
- Program pages exist without footage found: [ATF](https://www.atf.gov/about/body-worn-camera-program), [US Marshals](https://www.usmarshals.gov/what-we-do/body-worn-camera-program), [Capitol Police pilot](https://www.uscp.gov/media-center/press-releases/uscp-starts-body-worn-camera-pilot-program)

### Inferences
- Interior footage is spread over park and agency pages with no complete index, so monitoring means watching several news pages.

### Gaps
- Searches found no footage page for FBI, ATF, DEA, US Marshals, Secret Service, Capitol Police, BLM, Fish and Wildlife Service, or any tribal police department. That is absence from search, not proof that none exists.
- CBP and DVIDS pages were not opened, so a release after August 2025 could have been missed.

## Do any courts post footage as public exhibits?

### Takeaway
No court was found running a public video-exhibit portal. The usable court material found is one large set of unsealed federal immigration footage, hosted by the plaintiffs' law firm.

### Cited Findings
- Chicago Headline Club v. Noem: Judge Ellis ordered previously sealed bodycam videos made public, and the firm describes more than 50 GB (search index) — [Loevy advisory](https://www.loevy.com/new-video-evidence-in-chc-v-noem-released/)
- The firm's case page lists "Public Versions of Sealed Exhibits" folders dated from November 24, 2025 to May 8, 2026 (search index) — [Loevy case page](https://www.loevy.com/class-actions/government-accountability/chc-v-noem/); docket at [CourtListener](https://www.courtlistener.com/docket/71559589/chicago-headline-club-v-noem/)
- The government moved in May 2026 to exempt bodycam videos from California and Arizona from disclosure, and the case has ended (search index) — [Clearinghouse](https://clearinghouse.net/case/47034/)
- Oakland ICE arrest: seven videos were filed on the public docket on November 10, 2026, and the judge refused to seal them (search index, secondary source) — [Standing Record](https://standingrecord.com/entries/2026/10/17/federal-unlawful-detention-805d7a19)
- Minnesota: the court posts case documents for high-profile cases, but video exhibits are supplied for a fee (search index) — [exhibit release order](https://mncourts.gov/_media/migration/high-profile-cases/27-cr-21-7460/kp-exhibitreleaseorder.pdf), [order on BWC excerpts](https://mncourts.gov/_media/migration/high-profile-cases/27-cr-20-12951-tkl/ordergrantingmotion208072020.pdf)

### Inferences
- Court footage mostly reaches the public through law firms and newsrooms, not court websites.

### Gaps
- Not confirmed how the Loevy folders are hosted, whether they are still online, or how many files they hold.
- CourtListener was not opened. No evidence was found that it carries video exhibits.

## Are there vendor or multi-agency portals?

### Takeaway
None found. The public-facing vendor tools found are for collecting evidence from the public or handling requests, not for publishing footage.

### Cited Findings
- Axon release notes describe public portals for "Community Request" — [Axon release notes, October 2024](https://cdn.mediavalet.com/usva/axon/ScuusW2FFkG36dFLtxbN4Q/7l_I1DDChk-XW4J5J1xXZg/Original/Axon%20Release%20Notes%202024-10%20-%20EN_US.pdf)
- Granicus markets GovQA for handling bodycam records requests — [Granicus blog](https://granicus.com/blog/building-processes-for-body-worn-camera-video-foia-requests/)

### Inferences
- The statewide investigators listed above are the closest thing to multi-agency portals.

### Gaps
- CrimeReports was not checked. Searches for Vimeo showcase pages and civic video platforms returned nothing usable.

## Which academic and nonprofit collections exist?

### Takeaway
Judicial Watch's January 6 set is the largest nonprofit collection found. Academic datasets hold annotations, transcripts or coded data, not downloadable video.

### Cited Findings
- Judicial Watch: over 1,000 hours of DC police bodycam from January 6, released July 6, 2026 after a FOIA lawsuit (search index) — [announcement](https://www.judicialwatch.org/january-6-bodycam-videos/); viewing page given as [judicialwatch.org/january6bodycam](https://www.judicialwatch.org/january6bodycam). Its pages give both 1,627 and 1,630 as the count.
- CopFax: an independent index of 99 bodycam and dashcam incidents linked to original videos (search index) — [CopFax](https://copfax.org/bodycam). It also indexes commentary channels, for example [Steve Lehto](https://copfax.org/channels/steve-lehto), so it needs filtering.
- ArKaived: a metadata catalogue that plays footage at the department's own posting; search needs a free account (search index) — [ArKaived](https://archivebodycams.netlify.app/)
- ICPSR 39659 (New Jersey) describes transcripts generated from bodycam (search index) — [ICPSR 39659](https://www.icpsr.umich.edu/web/NACJD/studies/39659/versions/V1). ICPSR 39309 is restricted — [ICPSR 39309](https://www.icpsr.umich.edu/web/NACJD/studies/39309)
- Uvalde, Texas: county, city and school district released bodycam after a records lawsuit; no official download page was found (search index) — [KHOU](https://www.khou.com/article/news/special-reports/uvalde-school-shooting/uvalde-robb-elementary-shooting-records-bodycam-video/285-add35a25-85ac-41a7-ab38-a85c216647dc)

### Inferences
- Bodycam Files is excluded as a clips site: it sources from records requests, but its item titles are clip-style, for example ["Teen's Threat Backfires Instantly, Part 2"](https://bodycamfiles.com/watch/wait-till-my-dad-gets-here-teen-s-threat-backfires-instantly-part-2-4i85).

### Gaps
- Terms on automated use and reuse were read only for COPA's robots.txt and the Washington Post licence. Every other source still needs a terms check.
- To verify the rest, these hosts would need to be allowed in the session's network settings: www.cbp.gov, www.dvidshub.net, www.nps.gov, www.bia.gov, www.ice.gov, ag.ny.gov, www.njoag.gov, oag.maryland.gov, ispvideos.illinois.gov, portal.ct.gov, www.doj.nh.gov, opendata.jaxsheriff.org, mappingpoliceviolence.org, www.loevy.com, www.judicialwatch.org, archive.org, api.us.socrata.com, and the NextRequest and GovQA portals named above.
