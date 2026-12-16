import datetime as dt
import json
from pathlib import Path

import yaml

from collector import collect as c

ROOT = Path(__file__).resolve().parent.parent
CFG = yaml.safe_load(open(ROOT / "config.yaml"))
TODAY = dt.date(2026, 11, 2)


def test_match_keywords_and_exclusions():
    kw, ex = CFG["keywords"], CFG["exclude"]
    assert c.match("RFP Interactive Campus Map platform", kw, ex) == ["campus map", "interactive map"] or "campus map" in c.match("RFP Interactive Campus Map platform", kw, ex)
    assert c.match("Wayfinding Signage Design Services", kw, ex)
    assert c.match("360-Degree Virtual Tour Services", kw, ex)
    assert c.match("2026 Bicycle Lane Signage and Striping", kw, ex) == []
    assert c.match("Traffic sign wayfinding replacement", kw, ex) == []   # exclusion wins
    assert c.match("Hydraulic Door Breacher for SWAT", kw, ex) == []
    assert c.match("Website sitemap and SEO", kw, ex) == []


def test_iso_date_formats():
    assert c.iso_date("2026-07-15") == "2026-07-15"
    assert c.iso_date("07/15/2026") == "2026-07-15"
    assert c.iso_date("2026-08-11T17:00:00-05:00") == "2026-08-11"
    assert c.iso_date("Mon, 02 Nov 2026 07:00:00 +0000") == "2026-11-02"
    assert c.iso_date(None) == ""


class FakeResp:
    def __init__(self, data=None, content=b""):
        self._d, self.content = data, content
    def json(self):
        return self._d


class FakeHttp:
    def __init__(self, routes):
        self.routes = routes
    def get(self, url, **kw):
        return self.routes[url]
    def post(self, url, **kw):
        return self.routes[url]


def test_sources_and_merge(monkeypatch, tmp_path):
    monkeypatch.setenv("SAM_API_KEY", "x")
    fx = json.loads((ROOT / "tests" / "fixtures" / "samples.json").read_text())
    rss = (ROOT / "tests" / "fixtures" / "bids.rss").read_bytes()
    http = FakeHttp({
        "https://api.sam.gov/opportunities/v2/search": FakeResp(fx["sam"]),
        "https://api.grants.gov/v1/api/search2": FakeResp(fx["grants"]),
        c.NSW_BASE: FakeResp(fx["nsw"]),
        "https://webapi.legistar.com/v1/seattle/matters": FakeResp(fx["legistar"]),
        "https://example.gov/bids/rss": FakeResp(content=rss),
    })
    cfg = json.loads(json.dumps(CFG))
    cfg["sources"]["legistar"]["clients"] = ["seattle"]
    cfg["sources"]["legistar"]["enabled"] = True  # retired in config.yaml; keep its code path tested
    cfg["sources"]["pages"] = []
    cfg["sources"]["austender"] = {"enabled": False}
    cfg["sources"]["rss"] = [{"name": "Example City bids", "url": "https://example.gov/bids/rss", "region": "USA (TX)", "kind": "tender"}]
    found, health = c.run(cfg, TODAY, http=http)
    titles = {f["title"] for f in found}
    assert "Interactive Wayfinding Maps" in titles
    assert "Pump unit" not in titles
    assert any("virtual tour" in t.lower() for t in titles)
    assert any(h["source"] == "opengov" and h["status"] == "OFF" for h in health) or "opengov" not in c.SOURCES
    assert all(h["status"] in ("OK", "OFF") for h in health), health
    seen = {}
    pub = c.merge(found, seen, TODAY, 21)
    assert pub and all(p["new_today"] for p in pub)
    pub2 = c.merge(found, seen, TODAY + dt.timedelta(days=1), 21)
    assert not any(p["new_today"] for p in pub2)
    html = c.render_html({"generated_at": "x", "about": "y", "source_health": health,
                          "counts": {"published": len(pub), "new_today": 0}, "leads": pub})
    assert "not a tracker" in html and c.TRACKER_URL in html


def test_sam_skipped_without_key(monkeypatch):
    monkeypatch.delenv("SAM_API_KEY", raising=False)
    found, health = c.run({**CFG, "sources": {"sam_gov": CFG["sources"]["sam_gov"]}}, TODAY,
                          http=FakeHttp({}), fetchers={"sam_gov": c.src_sam})
    assert health[0]["status"] == "SKIPPED"


def test_sam_skipped_on_manual_run(monkeypatch):
    monkeypatch.setenv("SAM_API_KEY", "x")
    monkeypatch.setenv("SAM_SKIP", "true")
    found, health = c.run({**CFG, "sources": {"sam_gov": CFG["sources"]["sam_gov"]}}, TODAY,
                          http=FakeHttp({}), fetchers={"sam_gov": c.src_sam})
    assert health[0]["status"] == "SKIPPED"
    assert "manual run" in health[0]["note"]


def test_closed_leads_not_published():
    seen = {}
    old = c.make("rss", "a", title="Wayfinding design", closing="2026-10-01")
    old["matched"] = ["wayfinding"]
    pub = c.merge([old], seen, TODAY, 21)
    assert pub == []


# ---------------------------------------------------------------- tests for the live-run fixes
import pytest
import requests


class FnHttp:
    """Fake Http that answers with a function of (url, params) and records calls."""
    def __init__(self, fn):
        self.fn, self.calls = fn, []
    def get(self, url, params=None, **kw):
        self.calls.append((url, dict(params or {})))
        out = self.fn(url, params or {})
        if isinstance(out, Exception):
            raise out
        return FakeResp(out)


def http_error(code):
    r = requests.Response(); r.status_code = code
    return requests.HTTPError(f"{code} for url https://api.sam.gov/...?api_key=SECRET", response=r)


def test_nsw_open_only_follows_next_and_skips_closed():
    page2 = "http://tenders.nsw.gov.au/?event=public.api.tender.search&startRow=100"
    def fn(url, params):
        if params.get("event") == "public.api.planning.search":
            return {"releases": [{"planning": {"PlannedProcurementUUID": "pp1", "title": "Campus wayfinding upgrade (planned)"}}]}
        if params.get("event") == "public.api.tender.search":
            assert params["rfttype"] == "published"
            return {"releases": [{"tender": {"RFTUUID": "u1", "id": "A1", "title": "Wayfinding signage design",
                                             "tenderPeriod": {"endDate": "2026-12-01T14:00:00+11:00"}}}],
                    "links": {"next": page2}}
        assert url == page2.replace("http://", "https://")
        return {"releases": [
            {"parties": [{"name": "Sydney Olympic Park Authority", "roles": ["buyer"]}],
             "tender": {"RFTUUID": "u2", "id": "A2", "title": "Interactive map platform",
                        "tenderPeriod": {"endDate": "2026-11-20"}}},
            {"tender": {"RFTUUID": "u3", "id": "A3", "title": "Old wayfinding job",
                        "tenderPeriod": {"endDate": "2026-10-01"}}}], "links": {}}
    items, note = c.src_nsw(FnHttp(fn), CFG["sources"]["nsw_etendering"], TODAY)
    by = {i["title"]: i for i in items}
    assert "Old wayfinding job" not in by                       # closed: skipped
    assert by["Wayfinding signage design"]["url"].endswith("public.rft.show&RFTUUID=u1")
    assert by["Interactive map platform"]["buyer"] == "Sydney Olympic Park Authority"
    assert by["Campus wayfinding upgrade (planned)"]["kind"] == "forecast"
    assert "tender: 2" in note and "planning: 1" in note


def test_sam_pages_codes_and_partial_on_limit(monkeypatch):
    monkeypatch.setenv("SAM_API_KEY", "SECRET")
    def row(i, title, typ="Solicitation", naics="", psc=""):
        return {"noticeId": f"n{i}", "title": title, "type": typ, "naicsCode": naics, "classificationCode": psc,
                "postedDate": "2026-11-01", "responseDeadLine": "2026-12-01"}
    def fn(url, params):
        if params["offset"] == 0:
            return {"totalRecords": 3000, "opportunitiesData": [
                row(1, "Interactive Wayfinding Maps", naics="541370", psc="T099"),
                row(2, "Wayfinding maps award", typ="Award Notice"),
                row(3, "Brochure layout services", naics="541430"),
                row(4, "Topographic survey of base", naics="541370"),
                row(5, "Pump unit"),
                row(6, "Journal of Defense Analytics BPA", psc="T099"),
                row(7, "Nautical charts", naics="541370")]}
        return http_error(429)
    items, note = c.src_sam(FnHttp(fn), CFG["sources"]["sam_gov"], TODAY)
    assert "partial" in note
    found, _ = c.run({**CFG, "sources": {"sam_gov": CFG["sources"]["sam_gov"]}}, TODAY,
                     http=FnHttp(fn), fetchers={"sam_gov": c.src_sam})
    titles = {f["title"]: f for f in found}
    assert "Interactive Wayfinding Maps" in titles
    assert titles["Brochure layout services"]["matched"] == ["code:541430"]   # kept by code
    assert "Topographic survey of base" not in titles                          # exclusion wins
    assert "Wayfinding maps award" not in titles                               # award notices skipped
    assert "Pump unit" not in titles
    assert "Journal of Defense Analytics BPA" not in titles                    # T099 alone no longer keeps
    assert "Nautical charts" not in titles                                     # 541370 alone no longer keeps
    assert titles["Interactive Wayfinding Maps"]["url"] == "https://sam.gov/opp/n1/view"


def test_sam_error_never_leaks_key(monkeypatch):
    monkeypatch.setenv("SAM_API_KEY", "SECRET")
    _, health = c.run({**CFG, "sources": {"sam_gov": CFG["sources"]["sam_gov"]}}, TODAY,
                      http=FnHttp(lambda u, p: http_error(403)), fetchers={"sam_gov": c.src_sam})
    assert health[0]["status"] == "FAILED" and "SECRET" not in health[0]["note"]


def test_legistar_reports_failed_councils():
    def fn(url, params):
        if "/badcity/" in url:
            return http_error(401)
        return [{"MatterId": 7, "MatterGuid": "G-7", "MatterTitle": "Downtown wayfinding plan", "MatterIntroDate": "2026-10-30T00:00:00"}]
    cfg = {**CFG["sources"]["legistar"], "clients": ["seattle", "badcity"], "terms": ["wayfinding"]}
    items, note = c.src_legistar(FnHttp(fn), cfg, TODAY)
    assert items[0]["url"] == "https://seattle.legistar.com/LegislationDetail.aspx?ID=7&GUID=G-7"
    assert "1 councils OK" in note and "badcity (HTTP 401)" in note
    with pytest.raises(RuntimeError):
        c.src_legistar(FnHttp(lambda u, p: http_error(500)), cfg, TODAY)


def test_legistar_real_matters_become_leads():
    # Two real matters the live API returned for substringof('wayfinding',MatterTitle), Nov 2026.
    rows = {
        "austintexas": [{"MatterId": 26498, "MatterGuid": "AEBD68A1-6A21-42A6-B0BD-0E054A7CAF44", "MatterFile": "25-1873",
                         "MatterStatusName": "Agenda Ready", "MatterIntroDate": "2025-08-26T00:00:00",
                         "MatterTitle": "Briefing update on the Digital Kiosk program intended to provide digital, interactive wayfinding devices on City public rights-of-way. [Anthony Segura, Interim Director - Economic Development Department]."}],
        "denver": [{"MatterId": 22255, "MatterGuid": "A5F06D7C-C51F-4F6D-97DE-D4EA37F6EBBB", "MatterFile": "22-1188",
                    "MatterStatusName": "Adopted", "MatterIntroDate": "2022-09-20T00:00:00",
                    "MatterTitle": "A resolution approving a proposed On-Call Contract between the City and County of Denver and Selbert Perkins Design, Inc, concerning wayfinding design services at Denver International Airport.\r\nApproves an on-call contract with Selbert Perkins Design, Inc for $750,000 and 3 years to provide wayfinding design services for Denver International Airport in Council District 11 (202263638)."}],
    }
    def fn(url, params):
        client = url.split("/v1/")[1].split("/")[0]
        return rows[client] if "'wayfinding'" in params["$filter"] else []
    cfg = {**CFG, "sources": {"legistar": {**CFG["sources"]["legistar"], "clients": ["austintexas", "denver"], "enabled": True}}}
    found, health = c.run(cfg, TODAY, http=FnHttp(fn), fetchers={"legistar": c.src_legistar})
    assert health[0]["status"] == "OK" and health[0]["kept"] == 2
    urls = {it["url"] for it in found}
    assert "https://austintexas.legistar.com/LegislationDetail.aspx?ID=26498&GUID=AEBD68A1-6A21-42A6-B0BD-0E054A7CAF44" in urls
    assert all("wayfinding" in it["matched"] for it in found)


def test_legistar_client_names():
    clients = CFG["sources"]["legistar"]["clients"]
    assert "sacramento" in clients
    assert "cityofsacramento" not in clients and "chicago" not in clients   # both HTTP 500 on the API


def test_sam_long_lookback_split_into_years(monkeypatch):
    monkeypatch.setenv("SAM_API_KEY", "k")
    monkeypatch.setenv("SAM_DAYS_BACK", "700")
    seen = []
    def fn(url, params):
        seen.append((params["postedFrom"], params["postedTo"]))
        return {"totalRecords": 1, "opportunitiesData": [
            {"noticeId": "v1" if len(seen) == 2 else "x", "title": "Interactive Wayfinding Maps", "type": "Solicitation"}]}
    items, note = c.src_sam(FnHttp(fn), CFG["sources"]["sam_gov"], TODAY)
    assert seen == [("11/03/2025", "11/02/2026"), ("12/02/2024", "11/02/2025")]
    assert {i["id"] for i in items} == {c.lead_id("sam_gov", "x"), c.lead_id("sam_gov", "v1")}
    assert note.startswith("2 calls")


def test_pages_finds_matching_links_and_respects_robots(monkeypatch):
    html = """<html><body><a href="/bids/123">RFP 26-14 Campus Wayfinding and Signage Design</a>
    <a href="/bids/124">Roof replacement Building C</a><a href="mailto:x@y.edu">Email purchasing</a></body></html>"""
    class H:
        def get(self, url, check_robots=False, **kw):
            assert check_robots
            if "blocked" in url:
                raise PermissionError("robots.txt disallows")
            r = FakeResp(); r.text = html; return r
    pages = [{"name": "Example University", "url": "https://purchasing.example.edu/bids/", "region": "USA (TX)"},
             {"name": "Blocked City", "url": "https://blocked.example.gov/bids"}]
    cfg = {**CFG, "sources": {"pages": pages}}
    found, health = c.run(cfg, TODAY, http=H(), fetchers={"pages": c.src_pages})
    assert [f["url"] for f in found] == ["https://purchasing.example.edu/bids/123"]
    assert found[0]["buyer"] == "Example University"
    assert "1 pages OK" in health[0]["note"] and "Blocked City" in health[0]["note"]


def test_paged_list_stops_when_nothing_new():
    pages = {1: '<a href="/A/ExternalTenderDetails.htm?id=1">Wayfinding signage design - Tauranga</a>',
             2: '<a href="/A/ExternalTenderDetails.htm?id=2">Roading renewals</a>',
             3: '<a href="/A/ExternalTenderDetails.htm?id=2">Roading renewals</a>'}
    calls = []
    class H:
        def get(self, url, check_robots=False, **kw):
            n = int(url.split("page=")[1].split("&")[0]); calls.append(n)
            r = FakeResp(); r.text = pages[n]; return r
    cfg = [{"name": "GETS", "url": "https://www.gets.govt.nz/ExternalIndex.htm?page={page}&orderBy=date", "max_pages": 25}]
    items, note, _ = c.src_pages(H(), cfg, TODAY)
    assert calls == [1, 2, 3]                       # page 3 added nothing new: stop
    assert items[0]["url"] == "https://www.gets.govt.nz/A/ExternalTenderDetails.htm?id=1"


def test_austender_finds_feed_via_data_gov_au_and_reads_it():
    feed = b"""<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>
      <item><title>ATM 2026-114 Wayfinding Signage Strategy</title><link>https://www.tenders.gov.au/Atm/Show/abc</link>
      <dc:creator>Department of Defence</dc:creator><pubDate>Mon, 02 Nov 2026 07:00:00 +1100</pubDate></item>
      <item><title>Catering services</title><link>https://www.tenders.gov.au/Atm/Show/def</link></item></channel></rss>"""
    class H:
        def get(self, url, params=None, check_robots=False, **kw):
            if "package_show" in url:
                return FakeResp({"result": {"resources": [{"format": "RSS", "url": "https://www.tenders.gov.au/public_data/rss/rss.xml"}]}})
            assert url == "https://www.tenders.gov.au/public_data/rss/rss.xml" and check_robots
            return FakeResp(content=feed)
    found, health = c.run({**CFG, "sources": {"austender": {**CFG["sources"]["austender"], "enabled": True}}}, TODAY,
                          http=H(), fetchers={"austender": c.src_austender})
    assert health[0]["status"] == "OK", health
    assert [f["title"] for f in found] == ["ATM 2026-114 Wayfinding Signage Strategy"]
    assert found[0]["buyer"] == "Department of Defence" and found[0]["source"] == "austender"


def test_rss_one_bad_feed_and_google_alerts_links():
    good = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>City issues RFP for &lt;b&gt;wayfinding&lt;/b&gt; plan</title>
      <link href="https://www.google.com/url?rct=j&amp;url=https://city.example.gov/bids/42&amp;ct=ga"/>
      <updated>2026-11-02T01:00:00Z</updated></entry></feed>"""
    class H:
        def get(self, url, check_robots=False, **kw):
            if "bad" in url:
                raise PermissionError("robots")
            return FakeResp(content=good)
    items, note = c.src_rss(H(), [{"name": "GA wayfinding", "url": "https://www.google.com/alerts/feeds/1/2"},
                                  {"name": "Bad", "url": "https://bad.example/rss"}], TODAY)
    assert items[0]["url"] == "https://city.example.gov/bids/42"
    assert items[0]["title"] == "City issues RFP for wayfinding plan"
    assert "1 feeds OK" in note and "Bad" in note


def _page_items(html, name="Buyer"):
    class H:
        def get(self, url, check_robots=False, **kw):
            r = FakeResp(); r.text = html; return r
    cfg = {**CFG, "sources": {"pages": [{"name": name, "url": "https://bids.example.gov/bids.aspx"}]}}
    return c.run(cfg, TODAY, http=H(), fetchers={"pages": c.src_pages})[0]


def test_pages_uses_row_text_when_link_text_is_generic():
    html = """<table>
      <tr><td>RFP 26-07</td><td>Downtown Wayfinding Signage Design</td><td>Closes 12/01/2026</td>
          <td><a href="/bid/7">View</a></td></tr>
      <tr><td>RFP 26-08</td><td>Pool resurfacing</td><td><a href="/bid/8">Details</a></td></tr>
    </table>"""
    found = _page_items(html)
    assert [f["url"] for f in found] == ["https://bids.example.gov/bid/7"]
    assert "Downtown Wayfinding Signage Design" in found[0]["title"]
    assert "wayfinding" in found[0]["matched"]
    assert found[0]["id"] == c.lead_id("page", "https://bids.example.gov/bid/7")  # stable when the row text changes


def test_pages_one_item_per_row_with_its_best_link():
    # CivicPlus-style list: title link, then "Read on" and a document link in the same row
    html = """<ul>
      <li><a href="/doc/1.pdf">Download</a> <a href="bids.aspx?bidID=31">RFQ Campus Map and Virtual Tour</a>
          <a href="bids.aspx?bidID=31#more">Read on</a> Addendum 1 posted</li>
      <li><a href="bids.aspx?bidID=32">Snow removal services 2026-27</a> <a href="/doc/2.pdf">Download</a>
      <li><a href="bids.aspx?bidID=33">Annual report printing</a></li>
    </ul>"""
    found = _page_items(html)
    assert len(found) == 1                     # one lead for the row, not one per link
    f = found[0]
    assert f["url"] == "https://bids.example.gov/bids.aspx?bidID=31"
    assert f["title"] == "RFQ Campus Map and Virtual Tour"
    assert "Addendum 1 posted" in f["summary"]
    # same id as before the row change: link|link text
    assert f["id"] == c.lead_id("page", "https://bids.example.gov/bids.aspx?bidID=31|RFQ Campus Map and Virtual Tour")


def test_pages_unclosed_cells_do_not_leak_between_rows():
    html = """<table><tr><td>Library roof<td><a href="/b/1">View</a>
      <tr><td>Trail map and interpretive signage<td><a href="/b/2">View</a></table>"""
    found = _page_items(html)
    assert [f["url"] for f in found] == ["https://bids.example.gov/b/2"]


def test_pages_number_link_uses_row_text():
    html = """<table><tr><td><a href="/AT/ExternalTenderDetails.htm?id=35356533">35356533</a></td>
      <td>745-26-900-PS Wayfinding Signage Supplier Panel</td><td>Auckland Transport</td><td>6 Nov 2026</td></tr>
      <tr><td><a href="/X/ExternalTenderDetails.htm?id=1">35350001</a></td><td>Road resurfacing</td></tr></table>"""
    class H:
        def get(self, url, check_robots=False, **kw):
            r = FakeResp(); r.text = html; return r
    found, _ = c.run({**CFG, "sources": {"pages": [{"name": "GETS", "url": "https://www.gets.govt.nz/ExternalIndex.htm"}]}},
                     TODAY, http=H(), fetchers={"pages": c.src_pages})
    assert len(found) == 1 and "Wayfinding Signage Supplier Panel" in found[0]["title"]


@pytest.mark.parametrize("text,region,want", [
    # real row text from the watched pages (Dec 2026)
    ("April 6, 2026 @ 4:00 p.m. CST FB-26-016 RFP SaaS Virtual Campus Tours and Interactive Map Platform", "USA (AR)", "2026-04-06"),
    ("Oct. 27, 2025 REQUEST FOR PROFESSIONAL DESIGN SERVICES Collegewide Wayfinding Signage Nov. 12, 2025 @ noon", "USA (OH)", "2025-11-12"),
    ("Nov. 30, 2026 REQUEST FOR PROPOSAL Brand Strategy & Creative Collegewide Dec. 18, 2026 @ 5 p.m.", "USA (OH)", "2026-12-18"),
    ("35365145 Grow Manukau Health Park - Electronic Wayfinding RFP 12:00 PM 27 Nov 2026 (Pacific/Auckland UTC+13:00)", "New Zealand", "2026-11-27"),
    ("PROCF23-149 Open Expression of Interest Opened Mon, 24 February 2025 5:00 pm Closing Mon, 25 February 2030 5:00 pm", "Australia (VIC)", "2030-02-25"),
    ("RFT 20-2026/27 - FM Repeater Upgrade, Nullagine 02/12/2026 02/12/2026 12:00 AM 13/01/2027 10:00 AM", "Australia (WA)", "2027-01-13"),
    ("RFP 26-07 Downtown Wayfinding Signage Design Closes 12/01/2026", "USA (MN)", "2026-12-01"),
    # never a closing date: opened / posted dates, or a date with no closing cue
    ("Road Safety Services Register Opened Fri, 10 March 2023 9:15 am", "Australia (VIC)", ""),
    ("RFQ Trail Wayfinding Posted 12/01/2026", "USA (MN)", ""),
    ("Equipment for Auction. Auction will start the week of December 14, 2026.", "USA (MN)", ""),
    # unknown region: 03/04/2026 could be either order, so skip it; 20/01/2027 can only be day-first
    ("Signage RFQ due 03/04/2026", "Not stated", ""),
    ("Signage RFQ due 20/01/2027", "Not stated", "2027-01-20"),
])
def test_row_closing_dates(text, region, want):
    assert c._row_closing(text, region) == want


def test_pages_skip_rows_whose_closing_date_has_passed():
    html = """<table>
      <tr><td>April 6, 2026 @ 4:00 p.m. CST</td><td>FB-26-016 RFP SaaS Virtual Campus Tours and Interactive Map Platform</td>
          <td><a href="/bids/fb-26-016.pdf">FB-26-016 RFP Solicitation</a></td></tr>
      <tr><td>January 22, 2027 @ 1:00 p.m. CST</td><td>FB-27-020 RFP Campus Wayfinding and Interactive Map</td>
          <td><a href="/bids/fb-27-020.pdf">FB-27-020 RFP Solicitation</a></td></tr>
      <tr><td>RFQ Trail Wayfinding Signage</td><td><a href="/bids/7">View</a></td></tr>
    </table>"""
    class H:
        def get(self, url, check_robots=False, **kw):
            r = FakeResp(); r.text = html; return r
    pg = {"name": "UALR", "url": "https://ualr.edu/procurement/bids", "region": "USA (AR)"}
    items, note, _ = c.src_pages(H(), [pg], dt.date(2026, 12, 16))
    by = {i["url"].rsplit("/", 1)[-1]: i for i in items}
    assert "fb-26-016.pdf" not in by                         # closed in April: skipped
    assert by["fb-27-020.pdf"]["closing"] == "2027-01-22"    # open: closing date kept on the lead
    assert by["7"]["closing"] == ""                          # no date in the row: kept, closing unknown
    assert "1 closed rows skipped" in note


def test_pages_link_pattern_ignores_menus():
    # CivicPlus bids page: the menu has "County Campus Map", which matches a keyword but is not a bid
    html = """<nav><ul><li><a href="/map">County Campus Map</a></li><li><a href="/agendas">Agendas</a></li></ul></nav>
      <div class="bidItems"><a href="bids.aspx?bidID=471">RFP 14-26 Campus Wayfinding Signage Design</a></div>"""
    class H:
        def get(self, url, check_robots=False, **kw):
            r = FakeResp(); r.text = html; return r
    pg = {"name": "Madison County NY", "url": "https://www.madisoncounty.ny.gov/bids.aspx", "region": "USA (NY)"}
    found, _ = c.run({**CFG, "sources": {"pages": [pg]}}, TODAY, http=H(), fetchers={"pages": c.src_pages})
    assert "County Campus Map" in {f["title"] for f in found}          # without a pattern the menu leaks in
    found, _ = c.run({**CFG, "sources": {"pages": [{**pg, "link_pattern": r"bids\.aspx\?bidID=\d"}]}}, TODAY,
                     http=H(), fetchers={"pages": c.src_pages})
    assert [f["title"] for f in found] == ["RFP 14-26 Campus Wayfinding Signage Design"]
    assert found[0]["url"] == "https://www.madisoncounty.ny.gov/bids.aspx?bidID=471"


def test_every_page_link_pattern_compiles():
    import re
    for pg in CFG["sources"]["pages"]:
        if pg.get("link_pattern"):
            re.compile(pg["link_pattern"])


def test_gets_title_edit_keeps_the_same_lead():
    # same tender (RFx ID 35356533) before and after the buyer edits its title
    def page(title):
        return f"""<table><tr><td><a href="/AT/ExternalTenderDetails.htm?id=35356533">35356533</a></td>
          <td><a href="/AT/ExternalTenderDetails.htm?id=35356533">{title}</a></td>
          <td>NOI 5:00 PM 6 Nov 2026 (Pacific/Auckland UTC+13:00)</td><td>Auckland Transport</td></tr></table>"""
    def ids(title, pg):
        class H:
            def get(self, url, check_robots=False, **kw):
                r = FakeResp(); r.text = page(title); return r
        found, _ = c.run({**CFG, "sources": {"pages": [pg]}}, TODAY, http=H(), fetchers={"pages": c.src_pages})
        return [f["id"] for f in found]
    gets = next(p for p in CFG["sources"]["pages"] if p["name"] == "GETS (NZ) current tenders")
    before = ids("745-26-900-PS - Advance notice - Wayfinding Signage Supplier (WSSP) Panel", gets)
    after = ids("745-26-900-PS - Advance notice Update - Wayfinding Signage Supplier (WSSP) Panel", gets)
    assert len(before) == 1 and before == after
    assert before == [c.lead_id("page", "https://www.gets.govt.nz/AT/ExternalTenderDetails.htm?id=35356533")]
    # pages without key: link keep the old link + text id
    other = {k: v for k, v in gets.items() if k != "key"}
    assert ids("745-26-900-PS - Advance notice - Wayfinding Signage Supplier (WSSP) Panel", other) != before


def test_pages_health_has_per_page_counts():
    good = """<table>
      <tr><td>April 6, 2026 @ 4:00 p.m.</td><td><a href="/b/1">RFP 26-01 Campus Wayfinding Signage Design</a></td></tr>
      <tr><td>January 22, 2027 @ 1:00 p.m.</td><td><a href="/b/2">RFP 27-02 Interactive Map Platform</a></td></tr>
      <tr><td>January 29, 2027 @ 1:00 p.m.</td><td><a href="/b/3">IFB 27-03 Pool chemicals</a></td></tr></table>"""
    class H:
        def get(self, url, check_robots=False, **kw):
            if "down" in url:
                raise http_error(403)
            if "list" in url and "page=2" in url:
                raise http_error(503)
            r = FakeResp(); r.text = good.replace("/b/", f"/{url.rsplit('/', 1)[-1]}/") ; return r
    pages = [{"name": "Good", "url": "https://a.example.gov/bids", "region": "USA (AR)"},
             {"name": "Down", "url": "https://down.example.gov/bids", "region": "USA (AR)"},
             {"name": "List", "url": "https://list.example.gov/open?page={page}", "max_pages": 3, "region": "USA (AR)"}]
    _, health = c.run({**CFG, "sources": {"pages": pages}}, dt.date(2026, 12, 16),
                      http=H(), fetchers={"pages": c.src_pages})
    by = {p["name"]: p for p in health[0]["pages"]}
    assert by["Good"] == {"name": "Good", "status": "OK", "items": 2, "closed": 1, "kept": 1, "note": ""}
    assert by["Down"]["status"] == "FAILED" and by["Down"]["items"] == 0 and "403" in by["Down"]["note"]
    assert by["List"]["status"] == "PARTIAL" and by["List"]["items"] == 2 and by["List"]["note"].startswith("page 2:")
    assert health[0]["kept"] == sum(p["kept"] for p in by.values()) == 2
    assert all("_page" not in f for f in c.run({**CFG, "sources": {"pages": pages}}, dt.date(2026, 12, 16),
                                                http=H(), fetchers={"pages": c.src_pages})[0])


def test_pages_table_row_with_link_list_uses_the_table_row():
    # Merced: <tr> project name | open date | <ul><li> one link each </ul>; the <li> holds only its link
    html = """<table>
      <tr><td>RFP: 2027-02 Campus Wayfinding and Interactive Map Services</td><td>Open Date: January 20, 2027 at 2:00pm</td>
          <td><ul><li><a href="https://www.mccd.edu/wp-content/uploads/2026/12/RFP-2027-02.pdf">Notice to Bidders</a></li>
                  <li><a href="https://www.mccd.edu/wp-content/uploads/2026/12/ADDENDUM-No.1.pdf">Addendum No. 1</a></li></ul></td></tr>
      <tr><td>RFP: 2025-15 Wayfinding Consultant Services for Pedestrian Signage Program</td><td>Open Date: November 20, 2025 at 12:00pm</td>
          <td><ul><li><a href="https://www.mccd.edu/wp-content/uploads/2025/11/RFP-2025-15.pdf">Notice to Bidders</a></li></ul></td></tr>
    </table>
    <ul class="menu"><li><a href="/campus-map">Campus Map</a></li><li><a href="https://www.mccd.edu/wp-content/uploads/x/Intent-to-award.pdf">Intent to Award</a></li></ul>"""
    class H:
        def get(self, url, check_robots=False, **kw):
            r = FakeResp(); r.text = html; return r
    pg = {"name": "Merced", "url": "https://www.mccd.edu/bids/", "region": "USA (CA)", "link_pattern": r"mccd\.edu/wp-content/uploads/"}
    items, note, per = c.src_pages(H(), [pg], dt.date(2026, 12, 16))
    assert len(items) == 1 and per[0]["closed"] == 1                 # 2025-15 closed; menu and lone "Intent to Award" dropped
    assert items[0]["title"].startswith("RFP: 2027-02 Campus Wayfinding")  # titled by the row, not "Notice to Bidders"
    assert items[0]["closing"] == "2027-01-20"
    assert items[0]["url"].endswith("RFP-2027-02.pdf")


def _sam_row(i, title):
    return {"noticeId": f"n{i}", "title": title, "type": "Solicitation", "naicsCode": "", "classificationCode": "",
            "postedDate": "2026-11-01", "responseDeadLine": "2026-12-01"}


def test_sam_retries_once_after_a_timeout(monkeypatch):
    monkeypatch.setenv("SAM_API_KEY", "SECRET")
    monkeypatch.setattr(c, "SAM_RETRY_WAIT", 0)
    answers = [requests.ReadTimeout("read timed out: https://api.sam.gov/...?api_key=SECRET"),
               {"totalRecords": 1, "opportunitiesData": [_sam_row(1, "Campus Wayfinding Signage Design")]}]
    http = FnHttp(lambda u, p: answers.pop(0))
    items, note = c.src_sam(http, CFG["sources"]["sam_gov"], TODAY)
    assert [i["title"] for i in items] == ["Campus Wayfinding Signage Design"]
    assert len(http.calls) == 2 and http.calls[0][1] == http.calls[1][1]     # same call, sent again
    assert note.startswith("2 calls") and "retried after ReadTimeout" in note  # the timed-out call is counted
    assert "SECRET" not in note


def test_sam_two_timeouts_fail_without_leaking_the_key(monkeypatch):
    monkeypatch.setenv("SAM_API_KEY", "SECRET")
    monkeypatch.setattr(c, "SAM_RETRY_WAIT", 0)
    http = FnHttp(lambda u, p: requests.ReadTimeout("read timed out: https://api.sam.gov/...?api_key=SECRET"))
    _, health = c.run({**CFG, "sources": {"sam_gov": CFG["sources"]["sam_gov"]}}, TODAY,
                      http=http, fetchers={"sam_gov": c.src_sam})
    assert health[0]["status"] == "FAILED" and health[0]["note"] == "SAM.gov ReadTimeout"
    assert len(http.calls) == 2                                               # one retry only


def test_sam_timeout_after_first_page_keeps_partial_results(monkeypatch):
    monkeypatch.setenv("SAM_API_KEY", "SECRET")
    monkeypatch.setattr(c, "SAM_RETRY_WAIT", 0)
    def fn(url, params):
        if params["offset"] == 0:
            return {"totalRecords": 2000, "opportunitiesData": [_sam_row(1, "Interactive Map Platform")]}
        return requests.ReadTimeout("read timed out")
    http = FnHttp(fn)
    items, note = c.src_sam(http, CFG["sources"]["sam_gov"], TODAY)
    assert [i["title"] for i in items] == ["Interactive Map Platform"]
    assert "again; partial results" in note and len(http.calls) == 3
    assert "call cap" not in note


def test_sam_retry_stays_inside_max_calls(monkeypatch):
    monkeypatch.setenv("SAM_API_KEY", "SECRET")
    monkeypatch.setattr(c, "SAM_RETRY_WAIT", 0)
    http = FnHttp(lambda u, p: requests.ReadTimeout("read timed out"))
    with pytest.raises(RuntimeError, match="ReadTimeout"):
        c.src_sam(http, {**CFG["sources"]["sam_gov"], "max_calls": 1}, TODAY)
    assert len(http.calls) == 1                                               # no retry when it would pass the cap
