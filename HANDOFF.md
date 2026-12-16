# Handoff: Engage RFP collector (state at 16 Dec 2026)

For the next Claude / Claude Code session. Read this, `README.md` and `config.yaml` first.
(README's sources table is current as of #16. If anything disagrees, trust this file and config.yaml.)

## What this repo is
A daily lead collector for Engage by Disrupt (Engage Map + wayfinding/signage design, 360 tours, AR/VR,
illustrated maps, venue websites; markets USA, Australia, NZ). GitHub Actions runs it once a day, cron 19:15 UTC
(6:15 am Sydney), but GitHub starts it 2 to 25 hours late (median about 6 h). It publishes `docs/leads.json` to
https://hpal09.github.io/rfp-tracker/leads.json.

- It is NOT a tracker. The only tracker is the Claude artifact https://claude.ai/artifact/4DZuEfmBejjTNLyimLxYv7
  (rows live in its database: collections `pipeline`, `skipped`, `decisions`, `triage`, `portals`, `watchlist`,
  `run_log`, `link_submissions`). People outside the organization can open it.
- Claude's scheduled runs (skill `engage-rfp-finder`) read leads.json: Part A1 (7:25 am, step A1-0) and Weekly
  (Thu 9:10 am). Collector items are LEADS ONLY: nothing reaches Pipeline until Claude opens the official listing.

## House rules (non-negotiable)
Official APIs, official feeds and public pages only. robots.txt checked for every page/feed that isn't an API
(`Http.get(check_robots=True)`). Max 1 request/second/host, honest user agent. Never log in, never get around a
block (403/Cloudflare = remove the source and note why). No scraping Bonfire, BidNet, TenderLink, OpenGov,
BeaconBid, Jaggaer, VendorPanel buyer portals or other login portals. Never contact buyers. Never print or log the
SAM.gov API key. Manual workflow runs skip SAM.gov unless asked, so testing can't use up the ~10 calls a day.

## Changes in December 2026 (all merged to main)
| PR | Date | Change |
|---|---|---|
| #1 | 9 Dec | Legistar retired (every council answered 403); a second daily cron added |
| #2 | 9 Dec | Buying for Victoria public "Current tenders" list watched (all pages) |
| #3 | 9 Dec | SAM.gov capped at 4 calls a run while there were two runs a day |
| #4 | 10 Dec | Back to one scheduled run (the 06:37 UTC cron never fired); manual runs skip SAM.gov unless `include_sam`, `sam_days_back` or `sam_title` is set; `max_calls: 5` |
| #5 | 16 Dec | SAM.gov no longer keeps NAICS 541370 or PSC T099 notices on the code alone (16 kept 2 Nov to 15 Dec, none fitted). 541430 still kept by code |
| #6 | 16 Dec | Page watcher reads each row's closing date and skips rows already closed (see below) |
| #7 | 16 Dec | 7 more buyer bids pages; new per-page `link_pattern` option |
| #22 | 17 Dec | 5 state municipal league RFP boards watched (Oklahoma, Minnesota, Oregon, North Carolina, Vermont); "View the RFP" and "city's website" count as generic labels; a generic link with no project text above takes its own long paragraph |
| #20 | 16 Dec | Fairfax County Park Authority and Glenview Park District watched: a generic link outside any row takes the paragraphs above it; struck-through text ignored; "interpretative" spelling added to keywords; civic-scraper tested and dropped |
| #16 | 16 Dec | 6 more buyer bids pages from the tracker's Skipped rows (Lee's Summit, Seabrook, Cleveland Heights, SEPTA, Stockton, Spokane airport); generic links inside a card `<li>` take the card's text |
| #15 | 16 Dec | AU state portals: ACT, NT and Tasmania (open + future) public tender lists watched; QLD, WA, SA not (see below) |

### Page watcher closing dates (#6)
`_row_closing(text, region)` in `collector/collect.py`. A date in a row counts as the closing date only with a
closing cue next to it: a time of day (`@ 4:00 p.m.`, `5:00 PM 6 Nov 2026`, `noon`) or a word like due / closes /
deadline / opening. Dates after opened / posted / issued and similar never count (Victoria registers show only
`Opened ... 2023`). Latest closing-like date wins. Numeric dates follow the page's `region`: `USA...` month first,
`Australia...`/`New Zealand...` day first, anything else only unambiguous dates. Closed rows are skipped and counted
in the source note (`N closed rows skipped`); open rows carry `closing`, so `merge()` drops them once it passes.
Replayed on live pages 16 Dec: UALR 13 and Tri-C 82 closed rows skipped; Victoria (19) and East Pilbara (3) open
rows got real dates; no row with a future date was skipped.

### link_pattern (#7)
Optional regex per page entry; only links whose full address matches are read. Stops menus and footers becoming
leads (Madison County's menu item "County Campus Map" matched a keyword). The pages added before #7 don't use it.

## Sources (16 Dec 2026, after the source review)
| Source | Status | Notes |
|---|---|---|
| sam_gov | OK | All new federal notices, pages of 1000, filtered here; 3-day look-back; `max_calls: 5` of ~10/day; one retry after a timeout (#12). API doesn't return archived notices |
| pages | OK | 35 pages (see config): GETS NZ current + future, UALR, Tri-C, Merced, Washington County, Western Springs, Victoria, East Pilbara, ACT, NT, Tasmania open + future, Lee's Summit MO, Seabrook TX, Cleveland Heights OH, SEPTA, Stockton University, Spokane airport, Madison County NY, Little Canada MN, Sleepy Hollow NY, Medina NY, Atlanta Regional Commission, Cowlitz Tribe, Ocean County College, Fairfax County Park Authority, Glenview Park District, Town of Orleans MA, Bellingen (Have Your Say), municipal league RFP boards of OK, MN, OR, NC, VT. The best source by far |

## Source review (16 Dec 2026, #13)
Rule (16 Dec 2026): every source is live-tested; kept only if it works, removed if not, including ones
already off or dropped. Re-test dropped ones the same way before re-adding. Never get around a block.
| Source | Test on 16 Dec | Verdict |
|---|---|---|
| sam_gov | Works; real leads (BLM kiosks, VA wayfinding) | Kept |
| pages | 16 pages OK in a live dry run; real leads (Manukau, Western Springs, Washington County) | Kept |
| grants_gov | 20 search terms (wayfinding, interpretive signage, visitor experience, trail, tourism, museum, AR/VR...): 442 open/forecast grants, all broad federal funding programmes (best: Great American Digital Corridors, NEH Public Humanities, NPS Outdoor Recreation Legacy Partnership, NEA Grants for Arts). Grants.gov lists programmes, not grantees, so no buyer to bid to | Removed |
| legistar | HTTP 403 on every council (seattle, denver, austintexas...), from a non-GitHub machine too | Removed |
| nsw_etendering | HTTP 403 | Removed |
| austender | Feed HTTP 403 | Removed |
| opengov | Login portal (house rules); never ran | Removed |
| rss | No feed adds value: GETS RSS 403; VendorPanel public RSS works (348 items, 1 hit, noise) but the A1 Claude run already reads it; CivicPlus bid feeds can't be found (RSS.aspx is robots-disallowed). Google Alerts RSS is robots-disallowed | Removed |
| EKU page | Lists no solicitations, only a link to its Jaggaer portal | Removed |
| Bellingen page | Lists no tenders, only TenderLink/VendorPanel links (re-checked) | Stays removed |
| Marin, Planetizen, Upper Darby PA, City of Bishop CA | HTTP 403 | Stay removed |
| APA planning.org RFP list | HTTP 404 | Stays removed |
| Fairfax County Park Authority | Public, but links say only "Advertisement for Bid"; project name in a separate paragraph | Stays removed |
Also: Washington County and Western Springs got the CivicPlus `link_pattern` (Washington County 28 items to 9, the
Greenway RFQ still caught; Western Springs has no open bids). Live dry run after the review: 16 pages OK, 677 rows
(was 1,510), 124 closed skipped. The removed code is in git history (before #13).

## Performance 2 Nov to 15 Dec (review run on 16 Dec)
- Reliability: 43 of 44 expected scheduled runs fired; 1 failed at the push step (GitHub 500, 6 Nov); 0 test failures.
- Yield: about 35 distinct leads; about 11 plausible; only 3 open, new and useful: Grow Manukau Health Park
  electronic wayfinding (GETS; Engage bid on it), Western Springs wayfinding RFQ (page), Washington County MN
  Central Greenway trail wayfinding RFQ (page, 15 Dec).
- Noise: 21 records, almost all SAM.gov code-only matches (fixed by #5) and closed page rows (fixed by #6).

## Check on the next few daily runs
A manual collector run at 05:04 UTC on 16 Dec (SAM.gov skipped, as on every manual run) already published the
new format: only `sam_gov` and `pages`, 26 pages OK with per-page records, 858 rows, 15 leads published.
1. `sam_gov` kept count drops: no surveying, nautical chart or journal notices (#5), and a 541430 code-only
   notice needs a design word in its title (#14).
2. The `pages` note shows `closed rows skipped`; UALR FB-26-016 and Tri-C C20251144 are gone (#6).
3. The 7 leads marked `new_today` on 16 Dec were all already in the tracker, so A1 on 17 Dec should add no rows:
   Medina wayfinding RFP + Work Plan + Q&A (pipeline `url-7f6118403401fa50e3e0a056`, closed 3 Dec), Ocean County
   College Wayfinding Signage Refacing (pipeline `ocean-county-college--bid-26-27-b-1799`, closed 15 Oct),
   Cleveland Heights RFQ + Q&A (skipped `url-ca2c3aeda334f1f1e191a8de`), SEPTA Metro Wayfinding (skipped
   `url-dd719931cf55401741d065eb`). Medina and Ocean rows show no closing date, so they stay published for up to
   21 days; nothing to fix.
4. Stockton addenda and Spokane cards titled "Closed ..." may come up once as leads. They are not new tenders.
   From #20: Fort Willard (Fairfax, pipeline `url-f7b40f4c2b76093c76cbf0c3`, closing 2027-01-14) comes up once as a
   lead; it is already in Pipeline. Glenview's archived results may come up once each if one matches a keyword.
5. The A1 digest's SOURCE HEALTH should show "Collector/pages: 26 OK" and list only pages that are not OK.

## Scheduled run prompts (16 Dec)
The A1, A2 and Weekly runs are Claude scheduled tasks using the `engage-rfp-finder` skill (synced plugin, owned
outside this repo; its A1-0 text still describes the v7.1 collector of 2 Nov). Their prompts were changed on 16 Dec:
- First update, applied (confirmed by the session that edits the tasks): removed collector sources are not reported
  as failures; one "Collector/pages: N OK" line plus non-OK pages; robots.txt checked before any detail page;
  addenda, Q&A and "Closed" cards go to the tracked row's change_alert; A1 skips Buying for Victoria "New This Week"
  (the collector reads the full list) but keeps VendorPanel RSS (Queensland tenders come only through it); A1 skips
  the 10 `watchlist` records the collector reads (ARC, Little Canada, Madison County, Ocean County College, East
  Pilbara, SEPTA, Spokane, Stockton, Sleepy Hollow, Western Springs); A2 and Weekly add "collector candidate" to the
  notes of readable buyer lists they save.
- Second update, applied 16 Dec (confirmed by the session that edits the tasks; A2 has no expected-leads section):
  the Medina / Ocean "expected" lines above; a date check that replaces the UNDATED LEADS rule (a lead reaches the
  tracker only if an official page shows a closing date of today or later; leads the run can't date go to the
  digest under "UNDATED, NOT LOGGED" and, if likely Direct or Partner, to the 10-minute check, so nothing is missed);
  and a one-time cleanup of three undated Needs checking rows (Denver Airport 0000393628, Texas "Campus Virtual Tour
  Solution", Lee's Summit RFP-2026-053), which runs only on A1 of 17 Dec (Sydney) and is then to be deleted.
  Also in the prompts: login-blocked leads stay in Need checking only if an official date is visible; the
  collector's SAM.gov dates count as official; a collector page row's date is enough to decide whether to log but is
  checked on the page before Pipeline; a page lead with no date is opened on the buyer's page (robots.txt first for
  detail pages; Buying for Victoria's list row is the official listing) before the date check. All applied to A1, A2
  and Weekly on 16 Dec. The session that edits the tasks set a reminder for 10:00 Sydney on 17 Dec: if A1 ran, it
  removes the cleanup section and reports on Denver, the Texas virtual tour and Lee's Summit; if A1 failed, it
  leaves the section (it only works on the 17th) and says so. The removal may wait for approval in the app.
Why the date check: every undated aggregator lead checked so far was a year or more old (University of Montana x2,
Francis Marion University 2020, Joliet Junior College, a tourism website quick quote). The runs had suspected
Joliet and the quick quote, but the old rule told them to log undated leads anyway.

## Open items, in priority order
1. More buyer bids pages. DONE 16 Dec (#16) for the tracker's `skipped` collection (97 rows): every readable buyer
   site named there was fetched with `collector.Http` and replayed through `src_pages`.

   | Buyer page | Test on 16 Dec | Verdict |
   |---|---|---|
   | Lee's Summit MO solicitations | 3 current rows, titles + closing dates | Added |
   | Seabrook TX (CivicPlus) | 1 open bid (issued the wayfinding RFQ 2026-14 earlier) | Added |
   | Cleveland Heights OH RFP page (`bids.aspx` now redirects here) | Wayfinding RFQ + its Q&A (2 leads); closing date is in a separate row | Added |
   | SEPTA bids, `page/N/` | 42 rows over 2 pages; a page past the end falls back to page 1, so paging stops | Added |
   | Stockton University legal notices | 8 rows; addenda are separate links | Added |
   | Spokane International Airport | 15 cards (3 open); links say only "RFP Document", so the parser change below was needed | Added |
   | City of Carson CA | connection timed out twice | Not added |
   | Flagstaff AZ, Parker County Hospital District TX | pages only point to OpenGov | Not added |
   | Metrolink | PlanetBids only | Not added |
   | Port of Bellingham | page empty; RFPs over $100K go to Bonfire | Not added |
   | Glenview Park District | project name in a separate paragraph from the link; old bid results mixed in | Not added |

   Parser change: a generic link label ("RFP Document", "Addendum 1", new labels added to `GENERIC_LINK`) inside a
   `<li>` that holds only that link now uses the enclosing `<li>` card, like the `<tr>` rule from #11. Short menu
   words ("Search") are not generic labels, so menus are unchanged. Replay of all 25 saved pages: only Spokane changed.
   Live dry run: 26 pages OK, 858 rows. New keyword hits: Cleveland Heights wayfinding RFQ (+ Q&A) and SEPTA Metro
   Wayfinding, both already in the tracker's Skipped rows. Cleveland Heights' own page shows the RFQ now closes
   18 Dec 2026 12:00 pm EST (the tracker row says 14 Dec).
   Still open: the 45-tender test list (`claude/rfp-test-list-data.csv`, ask Mark), and buyers of rows added to
   Pipeline or Skipped after 16 Dec.
2. DONE 16 Dec (#9): GETS duplicates. The Auckland Transport panel's 3 ids came from the code changes of 2 Nov
   and were cleaned from state that day (3c67e51); none since 3 Nov. To stop a title edit making a second lead,
   both GETS pages now use `key: link` (id = tender link, which carries the RFx ID). Other pages keep link + text.
3. DONE 16 Dec (#10): `source_health` entry for `pages` now has a `pages` list, one record per watched page:
   status (OK / PARTIAL = a paged list failed after page 1 / FAILED), items, closed (skipped), kept, note. Live run
   16 Dec: all 18 OK; Victoria reads 89 rows and none match (read fine, nothing relevant).
   DONE 16 Dec (#11): Merced and East Pilbara got a `link_pattern`; Bellingen removed (its page lists no tenders,
   only TenderLink/VendorPanel links). Merced had never been matchable: each bid is a table row (name | open date |
   list of links) and the watcher took the innermost `<li>`, which holds only "Notice to Bidders". A `<li>` holding
   only its link inside a `<tr>` now uses the table row (menus, `<li>` in `<li>`, unchanged), and common document
   labels (Notice to Bidders, Addendum No. 1, Intent to Award, Bid Tabulation, Specifications...) are generic, so
   leads are titled by the row. Replay of all saved pages: only Merced, East Pilbara and Bellingen changed.
4. DONE 16 Dec (#12): SAM.gov retries once, 10 s after a timeout (all 3 failures Nov-Dec were ReadTimeout). The
   timed-out call counts against `max_calls`; no retry if it would pass the cap. A second timeout after earlier
   pages keeps those notices (note "partial results"); on the first page it fails as before.
5. DONE 16 Dec (#13): Grants.gov removed after testing better keywords (see Source review).
6. DONE 16 Dec (#14): SAM.gov 541430 reviewed. 2 Nov-15 Dec it kept 6 notices by code alone: 3 useful (Arrow Canyon
   kiosks x2, BLM, Partner leads in the tracker; Neal Smith NWR exhibits, FWS), 3 noise (Presidential Seal Items,
   NGA Visual Communications Services III RFI, Air University Multimedia Services RFI). None of the 3 useful ones
   matched a keyword, so the code stays; a code-only match now also needs a design-object word in the title
   (`code_words` in config: kiosk, exhibit, sign, signage, interpretive, wayfinding, map, panel, display...). On this
   data: all 3 useful kept, all 3 noise dropped. Re-check after a few weeks: did a useful 541430 notice get dropped?
7. DONE 16 Dec (#13): README sources table up to date.
8. DONE 16 Dec (#15): Australian state portals, each live-tested through `src_pages`:

   | Portal | Test on 16 Dec | Verdict |
   |---|---|---|
   | ACT Tenders `tenders.act.gov.au/tenders/open` | 11 rows = the page's "Records: 11"; real titles; closing date on 4 (rows with several UNSPSC lines pass the 400-char row limit and lose their row text) | Kept |
   | NT Tenders Online `/Tender/Search/Current?page=N` | 35 rows over 8 pages (5 a page; `size=` is ignored). Pattern needs `?status=Current` to skip the "Test eLodgement" button. No closing dates (cards are divs) | Kept |
   | Tenders Tasmania open for bids | 31 rows, one page, real titles + UNSPSC. Closing date sits in a separate "Closes:" row, not read | Kept |
   | Tenders Tasmania future opportunities | 35 rows, one page, `kind: forecast` | Kept |
   | QLD QTenders | JavaScript app; no public list or feed. QLD government tenders reach the Claude runs via VendorPanel's public RSS | Not added |
   | Tenders WA | tender search is robots-disallowed | Not added |
   | SA Tenders | open-tender search redirects to `/login` | Not added |

   0 keyword hits on the day (general government lists; they are for coverage). Live dry run: 20 pages OK, 787 rows,
   `published` and `new_today` unchanged. Leads from NT and Tasmania carry no closing date; the tracker check adds it.
9. DONE 16 Dec (#20): Fairfax County Parks and Glenview Park District now watched. A generic link outside any table
   row or list item ("Advertisement for Bid", "View Bid Information", "Bid Addendum"; navigation labels like
   "Learn more" excluded) takes the paragraphs and headings printed above it, back to the previous link block, plus
   its own paragraph. Links in one paragraph are one lead. Struck-through text (`<s>`, `<del>`, `<strike>`) is
   ignored, because Fairfax strikes old due dates. A time may now be followed by "prevailing local time, Thursday,"
   before its date. Replay of 26 saved pages: only Fairfax and Glenview changed. Fairfax gives Fort Willard, closing
   2027-01-14, and skips Rock Hill (3 Dec). Keyword "interpretative signage" added (Fort Willard's spelling).
10. DROPPED 16 Dec (#20): biglocalnews `civic-scraper`. It lists council agenda files by meeting name. Live test of
   the CivicPlus Agenda Centers of Seabrook, Madison County and Little Canada: 570 files, 0 keyword hits (titles like
   "City Council Meeting Agenda"). Matching would mean downloading and reading every agenda PDF, which duplicates the
   Civic IQ meeting signals A2 already reads.
11. DONE 16 Dec (#20): 45-tender test list (`rfp-test-list-data.csv`, kept outside this repo). Coverage now:
   of the 42 relevant tenders (3 are Skip fits), the collector would catch 20: 8 on watched buyer pages (Seabrook,
   UALR, Tri-C, Merced, Washington County, East Pilbara, Orleans, Bellingen), 9 on SAM.gov (all federal ones except
   "ArcGIS Indoors", a Stretch with no keyword), 3 on GETS. Orleans is counted although the list names COMMBUYS as
   its platform; that its own CivicPlus page carried the RFP too is not confirmed. The other 22 sit on login, script
   or blocked portals (OpenGov x4, BidNet x2, Jaggaer x2, PlanetBids, IonWave, Bonfire, MITN, NYSCR, Georgia
   Procurement Registry, AusTender, QTenders, ESBD/AggieBid, Marin County 403, Monash 403, planning.org 404, unknown
   x2): the collector can't read them, so they rely on A2's alert emails and Civic IQ.
   Added from it: Town of Orleans MA and Bellingen "Have Your Say" (where its RFQs are posted) pages; keywords
   "wayside exhibits", "waysides design", "wayside plan", "wayside design", "interpretive wayside(s)" (test list
   #33, #34) and "signage style guide", "sign style guide" (#37). Dry run with them: 30 pages OK, 882 rows, kept
   unchanged at 9, so no new noise. Not watchable (tested): Texas A&M, Monash, Auburn Hills, Broome, Wicomico,
   Valley Metro, SUNY Oneonta, Marin CCD, Elgin. Not caught by keywords, on purpose: #12 Helena College website
   redesign ("website redesign" would pull in many agency websites) and Stretch items #30, #38, #39.
12. DONE 17 Dec (#22): state municipal league RFP boards. Why: a deep web search on 17 Dec found one open Direct
   fit the system missed, the City of Cushing OK citywide wayfinding and signage RFQ (due 16 Dec 5:00 pm CST),
   posted only on the Oklahoma Municipal League's classifieds, not on any portal (Afton MN's map RFP in October was
   likewise only on the League of Minnesota Cities board). Small towns post RFQs on these boards instead of portals,
   so portal registrations can't catch them. Watched now: Oklahoma (classifieds, mostly jobs; keywords filter them),
   Minnesota, Oregon, North Carolina, Vermont. Not usable: Kansas, Maine, South Dakota, Idaho, Kentucky (403); Iowa
   (list built by script); Michigan (RFPs only to Business Alliance members); Pennsylvania (no public list); no
   public board found for Texas, Wisconsin, Colorado, Massachusetts, New Jersey, Missouri, Arkansas, Nebraska,
   Montana, Virginia, Georgia, Washington, Arizona, Utah. Parser: "View the RFP" and "city's website" are generic
   labels; a generic link with nothing above it takes its own paragraph if that is 40+ characters longer (Minnesota
   puts the whole RFP in one paragraph). Replay of 33 saved pages: only Minnesota and Oregon changed. A first try
   that also read `aria-label` was dropped: it made UALR's logo link an item. Dry run: 35 pages OK, 919 rows.
   The rest of that deep search: Downtown Davenport IA wayfinding (closed 13 Nov, own site), Frankston VIC
   (fabrication only), UFV (Canada); everything else was already in the tracker.
13. Still open: re-check `code_words` once a few weeks of new SAM.gov notices exist (did a useful 541430 notice
   get dropped?). Scheduled: a one-time cloud task runs this check at 9:06 am Sydney on 13 Jan 2027
   (https://claude.ai/code/routines/trig_01TScTotfKACf6dHWMYQfCua) and opens a PR only if a useful notice was dropped.

## Tracker note
16 Dec: Fort Willard (Fairfax County Park Authority, pipeline row `url-f7b40f4c2b76093c76cbf0c3`) deadline changed
by hand from 2026-12-17 to 2027-01-14, as the official page shows, on Himanshu's instruction; recorded in
`change_alert`. Bid Addendum 1 is listed on that page and was not opened.

16 Dec, later (on the user's instruction):
- Cleveland Heights "Citywide Wayfinding System Design Services RFQ" (skipped `url-ca2c3aeda334f1f1e191a8de`):
  deadline changed from 2026-12-14 5:00 PM EST to 2026-12-18 12:00 PM EST, as the city's RFP page shows (Status
  Open). Recorded in `change_alert`. The row is still hidden by triage. The Q&A PDF (DocumentCenter/View/24890)
  was not opened.
- Joliet Junior College "Virtual Campus Experience with AI and 3D Mapping" (skipped `url-eb217c1338cca03c0741adfa`)
  and the "Tourism Website and Mobile App" quick quote (skipped `url-298676daca6accd013f0662a`): ruled out as closed
  (expired 2025, confirmed by the user).
- Seen, not changed: Lee's Summit RFP-2026-053 Wayfinding Signage (skipped `city-of-lee-s-summit--rfp-2026-053`)
  is no longer on the city's open list (the collector read it on 16 Dec); covered by the cleanup in the second
  prompt update.

## Tests
`python -m pytest -q` (47 tests, fixtures in `tests/`). Add a test with every fix; prefer real row text from the
live pages. The workflow runs the tests before collecting, so a failing test stops the daily run.
