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
    page = """<table><tr><td>RFP 27-04 Campus Virtual Tour Platform</td><td><a href="/bids/27-04">View</a></td></tr>
      <tr><td>RFP 27-05 Pump unit replacement</td><td><a href="/bids/27-05">View</a></td></tr></table>"""
    page_resp = FakeResp(); page_resp.text = page
    http = FakeHttp({
        "https://api.sam.gov/opportunities/v2/search": FakeResp(fx["sam"]),
        "https://bids.example.gov/bids": page_resp,
    })
    cfg = json.loads(json.dumps(CFG))
    cfg["sources"]["pages"] = [{"name": "Example City", "url": "https://bids.example.gov/bids", "region": "USA (TX)"}]
    found, health = c.run(cfg, TODAY, http=http)
    titles = {f["title"] for f in found}
    assert "Interactive Wayfinding Maps" in titles
    assert "Pump unit" not in titles
    assert any("virtual tour" in t.lower() for t in titles)
    assert set(c.SOURCES) == {"sam_gov", "pages"}                      # the rest removed 16 Dec 2026 after live tests
    assert [h["source"] for h in health] == ["sam_gov", "pages"]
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
                row(3, "ARROW CANYON KIOSK SIGNS DESIGN AND PURCHASE", naics="541430"),
                row(8, "JB Andrews Presidential Seal Items", naics="541430"),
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
    assert titles["ARROW CANYON KIOSK SIGNS DESIGN AND PURCHASE"]["matched"] == ["code:541430"]  # code + a design word
    assert "JB Andrews Presidential Seal Items" not in titles                  # code alone, nothing we design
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


def _config_page(name):
    return next(pg for pg in CFG["sources"]["pages"] if pg["name"] == name)


def test_nt_tenders_pages_skip_the_test_elodgement_button():
    # NT Tenders Online (real markup, trimmed): 5 cards a page plus a "Test eLodgement" button on every page
    button = '<a href="/Tender/Details/62" class="btn btn-primary btn-thin"> Test eLodgement </a>'
    card = ('<div class="tender-card"><p class="tender-card__tender-number"> Quote {n} </p>'
            '<h3 class="tender-card__title"><a href="/Tender/Details/{id}?status=Current">{t}</a></h3>'
            '<p class="tender-card__closing-date"> Closing 20/01/2027 02:00 PM ACST </p></div>')
    pages = {1: button + card.format(n="T26-1341", id=26614, t="Darwin Region - Bushfires NT Headquarters - Roof Shade Structure"),
             2: button + card.format(n="T26-1350", id=26609, t="Alice Springs Desert Park - Interpretive Signage and Wayfinding"),
             3: button + card.format(n="T26-1350", id=26609, t="Alice Springs Desert Park - Interpretive Signage and Wayfinding")}
    calls = []
    class H:
        def get(self, url, check_robots=False, **kw):
            n = int(url.split("page=")[1]); calls.append(n)
            r = FakeResp(); r.text = pages[n]; return r
    pg = _config_page("NT Government Tenders Online")
    items, _, per = c.src_pages(H(), [pg], dt.date(2026, 12, 16))
    assert calls == [1, 2, 3]                                          # page 3 adds nothing new: stop
    assert [i["url"] for i in items] == ["https://tendersonline.nt.gov.au/Tender/Details/26614?status=Current",
                                         "https://tendersonline.nt.gov.au/Tender/Details/26609?status=Current"]
    assert per[0]["items"] == 2 and items[1]["region"] == "Australia (NT)"


def test_act_tenders_row_reads_title_and_closing_but_not_the_submit_link():
    # ACT Tenders (real markup, trimmed): title link, a submit-response icon link, and the dates in other cells
    html = """<table><tr id="tenderRow341936" data-tender-code="PICE0014979">
      <td class="tender-code-state"><b>PICE0014979</b><br><span class="tender-row-state">Open</span><br>Request for Tender</td>
      <td><div><div><a href="/tender/view?id=341936" class="strong tenderRowTitle"> Wayfinding Signage Strategy - Civic </a>
          <i class="fas fa-paperclip"></i></div><div><span class="line-item-detail">Issued by: City and Environment Directorate</span></div></div></td>
      <td class="tender-date"><span class="date_label_list">Released</span><br><span class="opening_date"> Thu, 03 December 2026 2:00 pm </span><br>
          <span class="date_label_list">Closing</span><br><span class="closing_date"> Tue, 19 January 2027 2:00 pm </span></td>
      <td><ul class="action-menu-column"><li><a href="/secure/tender/submitResponse?tenderId=341936"><i class="fas fa-paper-plane"></i></a></li></ul></td>
    </tr></table>"""
    class H:
        def get(self, url, check_robots=False, **kw):
            r = FakeResp(); r.text = html; return r
    items, _, _ = c.src_pages(H(), [_config_page("ACT Government Tenders")], dt.date(2026, 12, 16))
    assert [i["url"] for i in items] == ["https://www.tenders.act.gov.au/tender/view?id=341936"]
    assert items[0]["title"] == "Wayfinding Signage Strategy - Civic"
    assert items[0]["closing"] == "2027-01-19"                         # the closing date, not the released date


def test_card_li_with_generic_document_links_is_one_lead_titled_by_the_card():
    # Spokane airport (real markup, trimmed): each card is an <li>; its links only say "RFP Document", "Addendum 1"
    card = """<li class="wp-block-post"><div><span class="opportunity-status opportunity-status--open">Open</span></div>
      <span class="opportunity-dates">November 1, 2026 – December 15, 2026</span>
      <h2 class="wp-block-post-title">{title}</h2>
      <div><ul class="opportunity-pdfs"><li><a href="https://www.spokaneairports.com/wp-content/uploads/2026/10/{doc}.pdf" class="opportunity-pdf">RFP Document</a></li>
        <li><a href="https://www.spokaneairports.com/wp-content/uploads/2026/11/{doc}-Addend-1.pdf" class="opportunity-pdf">Addendum 1</a></li></ul></div></li>"""
    html = ('<ul class="wp-block-post-template">' + card.format(title="Terminal Wayfinding Signage Design, #27-45-9999-009", doc="27459999009-RFP")
            + card.format(title="Content Management System, #27-45-9999-003", doc="2745999900300-RFP") + "</ul>")
    class H:
        def get(self, url, check_robots=False, **kw):
            r = FakeResp(); r.text = html; return r
    items, _, _ = c.src_pages(H(), [_config_page("Spokane International Airport")], dt.date(2026, 12, 16))
    assert len(items) == 2                                             # one per card, not one per document link
    assert "Terminal Wayfinding Signage Design" in items[0]["title"]   # titled by the card, not "RFP Document"
    assert items[0]["url"].endswith("27459999009-RFP.pdf")


def test_short_menu_words_do_not_merge_into_the_menu_group():
    # Victoria's menu: <li>Tenders<ul><li><a>Search</a></li>...; "Search" is short, not a generic label
    html = """<ul class="nav"><li>Tenders <ul><li><a href="/tender/search">Search</a></li><li><a href="/tender/new">Current Tenders</a></li></ul></li></ul>"""
    p = c._Links(); p.feed(html); p.close()
    rows = {href: ctx for href, text, key, ctx in p.rows()}
    assert rows["/tender/search"] == "Search"                          # stays its own item, as before


def test_generic_link_below_its_project_paragraphs_takes_their_text():
    # Fairfax County Park Authority (real markup, trimmed): project text in paragraphs above links that only say
    # "Advertisement for Bid" / "Bid Addendum"; the old due date is struck through; an email link mid-project
    html = """<p>The following solicitations are open with the Fairfax County Park Authority.</p>
      <h2><strong>Construction Solicitations</strong></h2>
      <p><strong>Project:</strong> Fort Willard Historic Site - Interactive Interpretative Signage<br>
      Proposal Due: 2:00 p.m. prevailing local time, <s>Thursday, December 17, 2026</s> <strong>Thursday, January 14, 2027</strong></p>
      <p><a href="/procurement/sites/procurement/files/Assets/Documents/parks/Advertisement%20for%20Bid-Signage-Fort%20Willard.pdf">Advertisement for Bid</a><br>
         <a href="/procurement/sites/procurement/files/Assets/Documents/parks/Bid%20Addendum-1-Fort%20Willard%20.pdf">Bid Addendum</a></p>
      <p>______________________________</p>
      <p><strong><u>Project:</u></strong> Rock Hill Park Multi-Use Fields Construction.</p>
      <p><strong><u>Bids due date/time and location:</u></strong> Bids are to be submitted until 2:00 p.m. prevailing local time, Thursday, December 3, 2026.</p>
      <p><strong><u>Bid Documents:</u></strong> by emailing <a href="mailto:pm@fairfaxcounty.gov">pm@fairfaxcounty.gov</a> commencing Tuesday, November 10, 2026.</p>
      <p><a href="/procurement/sites/procurement/files/Assets/parks/Advertisement%20for%20Bid%20Rock%20Hill.pdf">Advertisement for Bid</a></p>"""
    class H:
        def get(self, url, check_robots=False, **kw):
            r = FakeResp(); r.text = html; return r
    items, _, per = c.src_pages(H(), [_config_page("Fairfax County Park Authority")], dt.date(2026, 12, 18))
    assert per[0]["closed"] == 1                                       # Rock Hill (due 3 Dec) skipped
    assert len(items) == 1                                             # Fort Willard: advertisement + addendum = one lead
    assert "Fort Willard Historic Site - Interactive Interpretative Signage" in items[0]["title"]
    assert items[0]["closing"] == "2027-01-14"                         # the struck-through 17 Dec is ignored
    assert items[0]["url"].endswith("Advertisement%20for%20Bid-Signage-Fort%20Willard.pdf")


def test_generic_link_paragraph_rule_reads_the_due_date_in_the_links_own_paragraph():
    # Glenview Park District (real markup, trimmed): heading, description paragraph, then "Sealed bids are due ... View Bid Information"
    html = """<div class="card"><h4><button>Park Center Interior Signage Installation</button></h4>
      <div class="card-body"><p>The Glenview Park District is seeking sealed bids for new interior wayfinding signage throughout Park Center.</p>
      <p>Sealed bids are due by <strong>1 p.m. on Tuesday, January 12, 2027. </strong>
         <a href="https://glenviewparks.org/wp-content/uploads/2026/12/ParkCenter_Wayfinding.pdf">View Bid Information</a></p></div></div>"""
    p = c._Links(); p.feed(html); p.close()
    [(href, text, key, ctx)] = list(p.rows())
    assert ctx.startswith("Park Center Interior Signage Installation The Glenview Park District")
    assert c._row_closing(ctx, "USA (IL)") == "2027-01-12"


def test_navigation_labels_do_not_take_the_paragraphs_above():
    # Tri-C: a "Learn more" link under a programme blurb is navigation, not a bid
    html = "<h3>Workforce Training</h3><p>Tri-C's Workforce Training provides training.</p><p><a href='/programs/#workforce'>Learn more</a></p>"
    p = c._Links(); p.feed(html); p.close()
    [(href, text, key, ctx)] = list(p.rows())
    assert key is None and "Workforce" not in ctx


def test_test_list_titles_missed_before_now_match():
    # claude/rfp-test-list-data.csv #33, #34 (NPS waysides) and #37 (Bellingen): real fits the keywords missed
    kw, ex = CFG["keywords"], CFG["exclude"]
    assert c.match("GRSA Waysides Design-Build (140P2125R0033)", kw, ex)
    assert c.match("Antietam National Battlefield Wayside Plan and Design", kw, ex)
    assert c.match("Request For Quotation: Signage Style Guide Creation", kw, ex)
    assert not c.match("Wayside Horn System Maintenance", kw, ex)       # rail equipment stays out


def test_league_rfp_paragraph_with_city_website_link_is_titled_by_the_paragraph():
    # League of Minnesota Cities (real markup, trimmed): one paragraph per RFP, link text only "city's website"
    html = """<h2>Requests for Proposals (RFPs)</h2>
      <p><a href="https://www.lmc.org/marketplace/how-to-advertise-marketplace/">Instructions to submit RFPs for this site.</a></p>
      <p>DOWNTOWN WAYFINDING PLAN. The City of Hopkins is seeking proposals for a downtown wayfinding and signage design plan.
         The RFP can be found on the <a href="https://www.hopkinsmn.com/1260/Wayfinding-RFP">city&#8217;s website.</a>
         Proposals are due by 4:30 p.m. on Friday, Jan. 29, 2027.</p>
      <p>2050 COMPREHENSIVE PLAN UPDATE. The City of South St. Paul is seeking proposals for its plan update.
         The RFP can be found on the <a href="https://www.southstpaulmn.gov/1166/2050-Comprehensive-Plan-Update-RFP">city&#8217;s website.</a>
         Proposals are due by 4:30 p.m. on Monday, Dec. 14, 2026.</p>"""
    class H:
        def get(self, url, check_robots=False, **kw):
            r = FakeResp(); r.text = html; return r
    items, _, per = c.src_pages(H(), [_config_page("League of Minnesota Cities RFPs")], dt.date(2026, 12, 17))
    assert per[0]["closed"] == 1                                       # South St. Paul (14 Dec) skipped
    assert [i["title"][:26] for i in items] == ["DOWNTOWN WAYFINDING PLAN. "]
    assert items[0]["closing"] == "2027-01-29"


def test_league_rfp_bold_title_paragraph_then_view_the_rfp():
    # League of Oregon Cities (real markup, trimmed): bold title paragraph, then a description ending in "View the RFP"
    html = """<p>Cities can post an RFP at no charge: <a href="mailto:loc@orcities.org">loc@orcities.org</a>.</p>
      <p>Looking for procurement RFPs? Visit the <a href="https://www.orcities.org/programs-services/services/npp">NPPGov Procurement page</a></p>
      <p><strong>City of Elgin - Parks Wayfinding Signage Plan</strong></p>
      <p>The City of Elgin is seeking proposals from park design firms. <a href="https://www.orcities.org/download_file/view/ee02998b/338">View the RFP&nbsp;</a></p>
      <p><strong>City of Depoe Bay - Accounting Services</strong></p>
      <p>The City of Depoe Bay is seeking proposals. <a href="https://www.orcities.org/download_file/view/53f558c1/338">View the RFP</a></p>"""
    class H:
        def get(self, url, check_robots=False, **kw):
            r = FakeResp(); r.text = html; return r
    items, _, _ = c.src_pages(H(), [_config_page("League of Oregon Cities RFPs")], dt.date(2026, 12, 17))
    assert [i["title"][:45] for i in items] == ["City of Elgin - Parks Wayfinding Signage Plan",
                                                "City of Depoe Bay - Accounting Services The C"]
