"""Engage RFP lead collector.

Gathers tender and early-signal leads from official APIs and feeds, keeps the
ones that match our keywords, removes duplicates, and publishes one list
(docs/leads.json) for Claude's daily RFP runs to verify.

Run:  python -m collector.collect            (uses config.yaml, writes docs/ and state/)
      python -m collector.collect --dry-run  (prints, writes nothing)
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.robotparser
from pathlib import Path

import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
USER_AGENT = "EngageRFPCollector/1.0 (+https://github.com/Hpal09/rfp-tracker; daily, polite)"
TIMEOUT = 30
UTC = dt.timezone.utc


# ---------------------------------------------------------------- HTTP helpers
class Http:
    """One request per second per host, an honest user agent, robots.txt for pages and feeds."""

    def __init__(self):
        self.s = requests.Session()
        self.s.headers["User-Agent"] = USER_AGENT
        self.last: dict[str, float] = {}
        self.robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}

    def _wait(self, url: str):
        host = urllib.parse.urlparse(url).netloc
        gap = time.time() - self.last.get(host, 0)
        if gap < 1.0:
            time.sleep(1.0 - gap)
        self.last[host] = time.time()

    def allowed(self, url: str) -> bool:
        p = urllib.parse.urlparse(url)
        base = f"{p.scheme}://{p.netloc}"
        if base not in self.robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                self._wait(base)
                r = self.s.get(base + "/robots.txt", timeout=TIMEOUT)
                if r.status_code >= 400:
                    rp = None  # no robots.txt: allowed
                else:
                    rp.parse(r.text.splitlines())
            except requests.RequestException:
                rp = None
            self.robots[base] = rp
        rp = self.robots[base]
        return True if rp is None else rp.can_fetch(USER_AGENT, url)

    def get(self, url, *, check_robots=False, **kw):
        if check_robots and not self.allowed(url):
            raise PermissionError(f"robots.txt disallows {url}")
        self._wait(url)
        r = self.s.get(url, timeout=TIMEOUT, **kw)
        r.raise_for_status()
        return r

    def post(self, url, **kw):
        self._wait(url)
        r = self.s.post(url, timeout=TIMEOUT, **kw)
        r.raise_for_status()
        return r


# ---------------------------------------------------------------- matching
def norm(s: str | None) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip()


def match(text: str, keywords: list[str], exclude: list[str]) -> list[str]:
    """Return the keywords found, or [] if none or if an exclusion phrase appears."""
    t = " " + re.sub(r"[^a-z0-9]+", " ", text.lower()) + " "
    def has(phrase):
        p = " " + re.sub(r"[^a-z0-9]+", " ", phrase.lower()).strip() + " "
        return p in t
    if any(has(x) for x in exclude):
        return []
    return [k for k in keywords if has(k)]


def excluded(text: str, exclude: list[str]) -> bool:
    t = " " + re.sub(r"[^a-z0-9]+", " ", text.lower()) + " "
    return any(" " + re.sub(r"[^a-z0-9]+", " ", x.lower()).strip() + " " in t for x in exclude)


def lead_id(source: str, key: str) -> str:
    return source + "-" + hashlib.sha256(key.encode()).hexdigest()[:16]


def iso_date(v) -> str:
    """Best-effort YYYY-MM-DD from the many date formats sources use; '' if unknown."""
    if not v:
        return ""
    s = str(v).strip()
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d",
                "%m/%d/%Y", "%m/%d/%Y %I:%M %p", "%a, %d %b %Y %H:%M:%S %z", "%a, %d %b %Y %H:%M:%S %Z",
                "%d/%m/%Y", "%b %d, %Y"):
        try:
            return dt.datetime.strptime(s, fmt).date().isoformat()
        except ValueError:
            pass
    m = re.search(r"\d{4}-\d{2}-\d{2}", s)
    return m.group(0) if m else ""


def make(source, key, *, title, buyer="", url="", posted="", closing="", region="", kind="tender", summary=""):
    return {
        "id": lead_id(source, key),
        "source": source,
        "kind": kind,  # tender | forecast
        "title": norm(title),
        "buyer": norm(buyer) or "Not stated",
        "region": region or "Not stated",
        "url": url,
        "posted": iso_date(posted),
        "closing": iso_date(closing),
        "summary": norm(summary)[:400],
    }


# ---------------------------------------------------------------- sources
SAM_SKIP_TYPES = ("award notice", "justification", "sale of surplus", "intent to bundle")


SAM_RETRY_WAIT = 10  # seconds before the one retry after a SAM.gov timeout


def src_sam(http: Http, cfg: dict, today: dt.date):
    """All notices posted in the last few days, read in pages of 1000, filtered here.

    A personal SAM.gov key allows only about 10 calls a day, so we do NOT run one
    search per keyword. We read everything new (a few pages) and match locally,
    which also catches titles our keyword list would not have searched for.
    Notices with our NAICS/PSC codes are kept even without a keyword ("code:..." in matched).
    Env overrides for one-off checks: SAM_DAYS_BACK (up to 1095, one call per year), SAM_TITLE.
    """
    key = os.environ.get("SAM_API_KEY", "").strip()
    if not key:
        raise RuntimeError("SKIPPED: no SAM_API_KEY secret yet")
    if os.environ.get("SAM_SKIP", "").strip().lower() == "true":
        raise RuntimeError("SKIPPED: manual run without SAM inputs (keeps the ~10 calls a day for the scheduled run)")
    days = max(1, min(int(os.environ.get("SAM_DAYS_BACK") or cfg.get("days_back", 3)), 1095))
    title = os.environ.get("SAM_TITLE", "").strip()
    # The API refuses ranges over a year, so long look-backs are split into yearly windows.
    windows, end = [], today
    while (today - end).days < days:
        start = max(end - dt.timedelta(days=364), today - dt.timedelta(days=days))
        windows.append((start.strftime("%m/%d/%Y"), end.strftime("%m/%d/%Y")))
        end = start - dt.timedelta(days=1)
    base = "https://api.sam.gov/opportunities/v2/search"
    max_calls = int(cfg.get("max_calls", 8))
    codes = {str(c) for c in cfg.get("naics", [])} | {str(c) for c in cfg.get("psc", [])}
    code_words = cfg.get("code_words", [])  # a code-only match also needs one of these in the title
    out, ids, notes, skipped, calls, total_all = [], set(), [], 0, 0, 0
    for frm, to in windows:
        page, read, total, record_offsets, seen_here = 0, 0, None, False, set()
        while calls < max_calls:
            params = {"api_key": key, "postedFrom": frm, "postedTo": to, "limit": 1000,
                      "offset": read if record_offsets else page}
            if title:
                params["title"] = title
            try:
                try:
                    data = http.get(base, params=params).json()
                except requests.Timeout as e:
                    # SAM.gov sometimes takes over TIMEOUT seconds (3 ReadTimeouts in 42 runs, Nov-Dec 2026).
                    # Retry once; the timed-out call counts against max_calls, as SAM.gov may have counted it.
                    calls += 1
                    if calls >= max_calls:
                        raise
                    notes.append(f"retried after {type(e).__name__}")
                    time.sleep(SAM_RETRY_WAIT)
                    data = http.get(base, params=params).json()
            except requests.HTTPError as e:
                code = e.response.status_code if e.response is not None else 0
                if code == 429 and calls:
                    notes.append("SAM.gov daily call limit reached; partial results")
                    break
                raise RuntimeError(f"SAM.gov HTTP {code}") from None  # never echo the URL: it holds the key
            except requests.Timeout as e:
                if ids:  # earlier pages were read: keep them
                    notes.append(f"SAM.gov {type(e).__name__} again; partial results")
                    break
                raise RuntimeError(f"SAM.gov {type(e).__name__}") from None
            except requests.RequestException as e:
                raise RuntimeError(f"SAM.gov {type(e).__name__}") from None
            calls += 1
            rows = data.get("opportunitiesData") or []
            total = int(data.get("totalRecords") or 0)
            new = [o for o in rows if str(o.get("noticeId")) not in seen_here]
            if page == 1 and rows and not record_offsets and len(new) < len(rows) / 2:
                record_offsets = True  # "offset" turned out to be a record offset, not a page number
            page += 1
            read += len(rows)
            for o in new:
                nid = str(o.get("noticeId") or o.get("solicitationNumber") or o.get("title"))
                seen_here.add(nid)
                if nid in ids:
                    continue
                ids.add(nid)
                typ = (o.get("type") or "")
                if any(x in typ.lower() for x in SAM_SKIP_TYPES):
                    skipped += 1
                    continue
                hit = [f"code:{c}" for c in (o.get("naicsCode"), o.get("classificationCode")) if c and str(c) in codes]
                if hit and code_words and not match(o.get("title") or "", code_words, []):
                    hit = []  # our code, but the title names nothing we design (e.g. "Presidential Seal Items")
                it = make("sam_gov", nid,
                    title=o.get("title"), buyer=o.get("fullParentPathName") or o.get("department"),
                    url=f"https://sam.gov/opp/{nid}/view",  # uiLink needs a SAM login; this page is public
                    posted=o.get("postedDate"), closing=o.get("responseDeadLine"),
                    region="USA (federal)",
                    kind="forecast" if any(x in typ.lower() for x in ("sources sought", "presolicitation", "special notice")) else "tender",
                    summary=f"{typ}; sol. {o.get('solicitationNumber','')}; NAICS {o.get('naicsCode','')}; PSC {o.get('classificationCode','')}; set-aside {o.get('typeOfSetAsideDescription') or 'none'}")
                if hit:
                    it["code_hits"] = hit
                out.append(it)
            if record_offsets:
                read = len(seen_here)
            if not rows or read >= total:
                break
        total_all += total or 0
        if total is not None and read < total and not any("limit" in n or "partial" in n for n in notes):
            notes.append(f"{frm}-{to}: read {read} of {total} (call cap {max_calls})")
        if calls >= max_calls or any("limit" in n or "partial" in n for n in notes):
            break
    summary = f"{calls} calls, {total_all} notices posted, {skipped} award/other skipped"
    return out, "; ".join([summary] + notes)


def _http_reason(e: Exception) -> str:
    r = getattr(e, "response", None)
    if r is not None:
        return f"HTTP {r.status_code}"
    return type(e).__name__


# Link text that says nothing about the tender ("View", "Details"...): use the row text instead.
GENERIC_LINK = re.compile(
    r"^(view|details?|view details|more|more info(rmation)?|read (more|on)|click here|here|download|"
    r"open|info|link|pdf|documents?|bid documents?|see more|learn more|view (the )?(bid|rfp|rfq)( information| document)?|view solicitation|advertisement for bids?|bid addend(um|a)|(the )?(city|town|county|village)['’]?s website|"
    r"notice to bidders|(notice of )?intent to award|addend(um|a)( no\.?)?\s*#?\s*\d*|bid tab(ulation)?|tally board|"
    r"(project |bid |additional bid )?spec(ification)?s|drawings|job walk sign[- ]in sheet|"
    r"notice of (award|rejection)|rejection notice|response workbook|"
    r"(rfp|rfq|rfi|ifb|itb|bid|solicitation) documents?|invitation to bid|(final )?bid matrix|"
    r"(preliminary |final )?bid opening results( \(all packages\))?|info(rmational)? meeting)"
    r"[\s.:>»›-]*$", re.I)
ROW_TAGS = {"tr", "li", "article", "dd"}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
# generic labels that are site navigation, not a bid's document: never titled by the paragraphs above them
NAV_LINK = re.compile(r"^(learn more|read more|read on|see more|more( info(rmation)?)?|click here|here|link|info)\W*$", re.I)
STRUCK = {"s", "del", "strike"}  # crossed-out text is superseded (Fairfax strikes the old due date)
BLOCK_TAGS = ROW_TAGS | {"div", "p", "td", "th", "dt", "section", "table", "tbody", "ul", "ol", "dl",
                         "h1", "h2", "h3", "h4", "h5", "h6", "header", "footer", "nav", "main", "body"}
# HTML lets these close themselves: a new <tr> closes the open row (and its cell), a new <li> the open
# item, and so on, but only up to the enclosing table or list.
IMPLICIT_CLOSE = {
    "tr": ({"tr", "td", "th"}, {"table", "tbody"}),
    "td": ({"td", "th"}, {"tr", "table"}), "th": ({"td", "th"}, {"tr", "table"}),
    "li": ({"li"}, {"ul", "ol"}),
    "dd": ({"dd", "dt"}, {"dl"}), "dt": ({"dd", "dt"}, {"dl"}),
    "p": ({"p"}, BLOCK_TAGS - {"p"}),
}


class _Links(__import__("html.parser").parser.HTMLParser):
    """Collect every link on a page with its own text and the text of the block it sits in
    (table row, list item...). Row text catches bids whose link only says "View" or "Details"."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self._href, self._text, self._stack = [], None, [], []
        # paragraphs and headings since the last block that held a link: the project text that a
        # generic link ("Advertisement for Bid") printed below it belongs to (Fairfax, Glenview)
        self._before, self._had_link, self._snap, self._struck = [], False, "", 0
    def handle_starttag(self, tag, attrs):
        if tag in STRUCK:
            self._struck += 1
        if tag in HEADINGS:
            self._before = []  # a heading starts a new project
        if tag in BLOCK_TAGS:
            closes, scope = IMPLICIT_CLOSE.get(tag, (set(), set()))
            for i in range(len(self._stack) - 1, -1, -1):
                t = self._stack[i][0]
                if t in scope and t not in closes:
                    break
                if t in closes:
                    del self._stack[i:]
            self._stack.append((tag, []))
        if tag == "a":
            a = dict(attrs); self._href, self._text = a.get("href"), [a.get("title") or ""]
            self._snap = " ".join(self._before)
    def handle_data(self, data):
        if self._struck:
            return
        for _, buf in self._stack:
            buf.append(data)
        if self._href is not None:
            self._text.append(data)
    def handle_endtag(self, tag):
        if tag in STRUCK and self._struck:
            self._struck -= 1
        if tag == "a" and self._href is not None:
            self.links.append((self._href, norm(" ".join(self._text)), list(self._stack), self._snap))
            if not self._href.startswith(("mailto:", "tel:", "javascript:", "#")):
                self._had_link = True  # an email address in a paragraph doesn't end the project text
            self._href = None
        elif tag in BLOCK_TAGS and any(t == tag for t, _ in self._stack):
            buf = next(b for t, b in reversed(self._stack) if t == tag)
            if self._had_link:
                self._before, self._had_link = [], False
            elif tag == "p" or tag in HEADINGS:
                self._before.append(norm(" ".join(buf)))
            while self._stack and self._stack.pop()[0] != tag:
                pass

    def rows(self):
        """Yield (href, link_text, row_key, context_text). row_key groups links of one table row or
        list item; context_text is the text of that row (or of the nearest short block)."""
        joined = {}
        def txt(buf):
            if id(buf) not in joined:
                joined[id(buf)] = norm(" ".join(buf))
            return joined[id(buf)]
        for href, text, stack, before in self.links:
            row_key, ctx = None, ""
            for tag, buf in reversed(stack):  # innermost row first
                t = txt(buf)
                if tag in ROW_TAGS and len(t) <= 400:
                    generic = bool(GENERIC_LINK.match(text))  # a label, not a short menu word like "Search"
                    if row_key is None or (ctx == text and (tag == "tr" or generic)):
                        row_key, ctx = id(buf), t
                    if ctx != text or tag == "tr":
                        break  # a <li> holding only its link inside a table row (Merced: <tr> name | date |
                               # <ul><li>link) uses the table row; so does a generic link ("RFP Document")
                               # inside a card that is itself a <li> (Spokane airport). Menus (<li> in <li>
                               # with real link text) stay as they were
            if row_key is None:
                for tag, buf in reversed(stack):
                    t = txt(buf)
                    if len(t) > len(text) and len(t) <= 300:
                        ctx = t
                        break
                own = txt(stack[-1][1]) if stack else ""
                if (before.strip() or len(own) > len(text) + 40) and GENERIC_LINK.match(text) and not NAV_LINK.match(text):
                    # a generic link outside any row, printed below its project's paragraphs: use them,
                    # plus the link's own paragraph (Glenview puts the due date there); links of one
                    # paragraph share one item
                    # (or, with nothing above, its own long paragraph: League of Minnesota Cities)
                    ctx = re.sub(r"^[\W_]+", "", norm(before + " " + own))[:800]
                    row_key = ("before", id(stack[-1][1])) if stack else None
            yield href, text, row_key, ctx


_MONTH = (r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
          r"sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
_ROW_DATE = re.compile(
    rf"\b{_MONTH}\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+(\d{{4}})\b"        # April 6, 2026 / Nov. 12, 2025
    rf"|\b(\d{{1,2}})(?:st|nd|rd|th)?\s+{_MONTH}\.?,?\s+(\d{{4}})\b"       # 6 Nov 2026 / Mon, 25 February 2030
    r"|\b(\d{1,2})/(\d{1,2})/(\d{4})\b"                                     # 12/01/2026 (order from region)
    r"|\b(\d{4})-(\d{2})-(\d{2})\b", re.I)                                  # 2026-12-01
_TIME = r"(\d{1,2}(:\d{2})?\s*[ap]\.?\s?m\b\.?|noon|midnight)"
# what may sit between a time and its date: "2:00 p.m. prevailing local time, Thursday, December 3, 2026"
_TIME_GAP = (r"(\s*(prevailing|local|eastern|central|mountain|pacific|standard|daylight|time|[ecmp][sd]?t|aest|aedt|nzdt|nzst)\b\.?)*"
             r"\W*((mon|tues?|wed(nes)?|thu(rs)?|fri|sat(ur)?|sun)(day)?\W*)?$")
# Nearest cue word before a date decides: "Opened Fri, 10 March 2023 9:15 am" is not a closing date.
_CUE = re.compile(r"\b(open(?:ed|s)|posted|published|issued|released|advertised|added|updated"
                  r"|due|clos(?:es|ing|e)|deadline|submi\w*|opening)\W", re.I)
_NOT_CLOSING = {"opened", "opens", "posted", "published", "issued", "released", "advertised", "added", "updated"}


def _row_closing(text: str, region: str) -> str:
    """Closing date (YYYY-MM-DD) in a bid page's row text, or ''. A date counts only with a closing cue
    next to it: a time of day ("@ 4:00 p.m.", "5:00 PM 6 Nov 2026", "noon") or a word like due / closes /
    deadline. Dates after "opened", "posted" and the like never count. The latest such date wins, so a
    row is treated as closed only when every closing-like date in it has passed."""
    if not text:
        return ""
    month_first = region.startswith("USA")
    day_first = region.startswith(("Australia", "New Zealand"))
    months = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
    best = ""
    for m in _ROW_DATE.finditer(text):
        g = m.groups()
        try:
            if g[0]:
                d = dt.date(int(g[2]), months.index(g[0][:3].lower()) + 1, int(g[1]))
            elif g[3]:
                d = dt.date(int(g[5]), months.index(g[4][:3].lower()) + 1, int(g[3]))
            elif g[6]:
                a, b, y = int(g[6]), int(g[7]), int(g[8])
                if not (month_first or day_first) and a <= 12 and b <= 12 and a != b:
                    continue  # unknown region and 03/04/2026 could be either: skip
                day_order = day_first or (not month_first and a > 12)
                d = dt.date(y, b, a) if day_order else dt.date(y, a, b)
            else:
                d = dt.date(int(g[9]), int(g[10]), int(g[11]))
        except ValueError:
            continue
        before, after = text[max(0, m.start() - 30):m.start()], text[m.end():m.end() + 20]
        cues = list(_CUE.finditer(before + " "))
        word = cues[-1].group(1).lower() if cues else ""
        if word in _NOT_CLOSING:
            continue
        near = text[max(0, m.start() - 60):m.start()]
        if not (word or re.search(_TIME, after[:15], re.I) or re.search(_TIME + _TIME_GAP, near, re.I)):
            continue
        best = max(best, d.isoformat())
    return best


def _meaningful(text: str) -> bool:
    # a bare reference ("35356533", "745-26-900-PS": one word with digits) says nothing about the tender: use the row text
    return len(text) >= 8 and not GENERIC_LINK.match(text) and not re.fullmatch(r"\S*\d\S*", text)


def src_pages(http: Http, cfg: list, today: dt.date):
    """Public bid pages of target buyers. Each table row / list item with a link becomes one item
    (keyword filtering happens in run(), on the link text plus the row text); links outside rows
    are items of their own. robots.txt is checked for every page."""
    out, failed, closed = [], [], 0
    per_page = []  # one record per watched page; run() adds how many of its items matched (kept)
    for pg in cfg or []:
        stat = {"name": pg.get("name", pg["url"]), "status": "OK", "items": 0, "closed": 0, "kept": 0, "note": ""}
        per_page.append(stat)
        # A url with {page} is a paged list: pages 1..max_pages, stopping when a page adds nothing new.
        pages = range(1, int(pg.get("max_pages", 1)) + 1) if "{page}" in pg["url"] else [None]
        seen_links = set()
        where = f"Link on {pg.get('name', '')} page {pg['url'].replace('{page}', '1')}"
        # optional: only links whose address matches (e.g. CivicPlus "bids.aspx?bidID="), so the
        # site's menus and footers ("County Campus Map") never become leads
        only = re.compile(pg["link_pattern"], re.I) if pg.get("link_pattern") else None
        for n in pages:
            url = pg["url"].replace("{page}", str(n)) if n else pg["url"]
            try:
                r = http.get(url, check_robots=True)
            except Exception as e:
                failed.append(f"{pg.get('name', pg['url'])} ({_http_reason(e)})")
                # a paged list that fails after page 1 still has the earlier pages' rows
                stat["status"] = "PARTIAL" if stat["items"] or stat["closed"] else "FAILED"
                stat["note"] = (f"page {n}: " if n and n > 1 else "") + _http_reason(e)
                break
            parser = _Links(); parser.feed(r.text); parser.close()
            # one item per row: its first meaningful link, else its first link
            picked, order = {}, []
            for href, text, row_key, ctx in parser.rows():
                if not href or href.startswith(("mailto:", "javascript:", "#", "tel:")):
                    continue
                if only and not only.search(urllib.parse.urljoin(url, href)):
                    continue
                if not _meaningful(text) and (len(ctx) < 8 or ctx == text):
                    continue  # a "View" / "Addendum No. 1" link with no other text says nothing
                if row_key is None and _meaningful(text):
                    ctx = ""  # outside a row the nearby text may belong to other links
                key = row_key if row_key is not None else ("link", len(order))
                cur = picked.get(key)
                if cur is None:
                    picked[key] = (href, text, ctx); order.append(key)
                elif not _meaningful(cur[1]) and _meaningful(text):
                    picked[key] = (href, text, ctx)
            added = 0
            for key in order:
                href, text, ctx = picked[key]
                link = urllib.parse.urljoin(url, href)
                if link in seen_links:
                    continue
                seen_links.add(link); added += 1
                closing = _row_closing(ctx or text, pg.get("region", ""))
                if closing and closing < today.isoformat():
                    closed += 1; stat["closed"] += 1
                    continue  # the row's closing date has passed (UALR, Tri-C keep old bids listed)
                title = text if _meaningful(text) else ctx[:200]
                extra = ctx if ctx and ctx != title else ""
                # id: link + its own text, as before; a "View" link's row text can change (addenda), so link only.
                # key: link pages (GETS) always use the link: its RFx ID is stable, while titles get edited
                key = link + "|" + text if _meaningful(text) and pg.get("key") != "link" else link
                out.append(make("page", key, title=title, buyer=pg.get("name", ""), url=link, closing=closing,
                                region=pg.get("region", "Not stated"), kind=pg.get("kind", "tender"),
                                summary=(extra[:300] + " | " if extra else "") + where))
                out[-1]["_page"] = stat["name"]; stat["items"] += 1
            if n and not added:
                break
    if failed and len(failed) == len(cfg or []):
        raise RuntimeError("all pages failed: " + ", ".join(failed[:6]))
    return out, (f"{len(cfg or []) - len(failed)} pages OK; {closed} closed rows skipped"
                 + (f"; failed: {', '.join(failed)}" if failed else "")), per_page


# Removed 16 Dec 2026 after live tests (see HANDOFF.md, "Source review"): grants_gov, nsw_etendering,
# legistar, rss, austender, opengov. They are in git history if one ever becomes usable again.
SOURCES = {
    "sam_gov": src_sam,
    "pages": src_pages,
}


# ---------------------------------------------------------------- main
def run(cfg: dict, today: dt.date, http: Http | None = None, fetchers: dict | None = None):
    http = http or Http()
    fetchers = fetchers or SOURCES
    health, found = [], []
    for name, fn in fetchers.items():
        scfg = cfg["sources"].get(name)
        if scfg is None or (isinstance(scfg, dict) and not scfg.get("enabled", True)):
            health.append({"source": name, "status": "OFF", "items": 0, "kept": 0, "note": ""})
            continue
        try:
            res = fn(http, scfg, today)
            items, note, *details = res if isinstance(res, tuple) else (res, "")
            details = details[0] if details else None  # per-page records (pages source)
            by_page = {d["name"]: d for d in details or []}
            kept = 0
            sample = [i["title"][:70] for i in items[:3]]
            print(f"[{name}] {len(items)} items; sample: {sample}", file=sys.stderr)
            for it in items:
                text = it["title"] + " " + it["summary"]
                hits = match(text, cfg["keywords"], cfg["exclude"])
                codes = it.pop("code_hits", [])
                page = by_page.get(it.pop("_page", None))
                if not hits and codes and not excluded(text, cfg["exclude"]):
                    hits = codes  # our NAICS/PSC code, no exclusion phrase
                if hits:
                    it["matched"] = hits
                    found.append(it); kept += 1
                    if page:
                        page["kept"] += 1
            health.append({"source": name, "status": "OK", "items": len(items), "kept": kept, "note": note[:600]})
            if details is not None:
                health[-1]["pages"] = details
        except Exception as e:
            msg = str(e)
            status = "SKIPPED" if msg.startswith("SKIPPED") else "FAILED"
            health.append({"source": name, "status": status, "items": 0, "kept": 0, "note": msg[:600]})
    return found, health


def merge(found: list[dict], seen: dict, today: dt.date, publish_days: int):
    """Add first_seen to new leads, keep the state, return leads to publish (newest first)."""
    found = list({it["id"]: it for it in found}.values())  # same lead from several searches
    for it in found:
        prev = seen.get(it["id"])
        it["first_seen"] = prev["first_seen"] if prev else today.isoformat()
        it["new_today"] = prev is None
        seen[it["id"]] = it
    cutoff = (today - dt.timedelta(days=publish_days)).isoformat()
    pub = [v for v in seen.values() if v["first_seen"] >= cutoff
           and not (v.get("closing") and v["closing"] < today.isoformat())]
    for v in pub:
        if v["id"] not in {f["id"] for f in found}:
            v["new_today"] = False
    pub.sort(key=lambda v: (v["first_seen"], v.get("posted", "")), reverse=True)
    # forget leads older than 120 days so the state file stays small
    old = (today - dt.timedelta(days=120)).isoformat()
    for k in [k for k, v in seen.items() if v["first_seen"] < old]:
        del seen[k]
    return pub


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--config", default=str(ROOT / "config.yaml"))
    a = ap.parse_args(argv)
    cfg = yaml.safe_load(open(a.config))
    now = dt.datetime.now(UTC)
    today = now.date()
    found, health = run(cfg, today)
    state_path = ROOT / "state" / "seen.json"
    seen = json.loads(state_path.read_text()) if state_path.exists() else {}
    pub = merge(found, seen, today, cfg.get("publish_days", 21))
    doc = {
        "generated_at": now.isoformat(timespec="seconds"),
        "about": "Leads only. Each item must be verified on the buyer's official page before it is treated as a tender.",
        "source_health": health,
        "counts": {"published": len(pub), "new_today": sum(1 for p in pub if p["new_today"])},
        "leads": pub,
    }
    if a.dry_run:
        print(json.dumps(doc, indent=2)[:5000]); return 0
    (ROOT / "docs").mkdir(exist_ok=True); (ROOT / "state").mkdir(exist_ok=True)
    (ROOT / "docs" / "leads.json").write_text(json.dumps(doc, indent=2))
    state_path.write_text(json.dumps(seen, indent=1))
    (ROOT / "docs" / "index.html").write_text(render_html(doc))
    print(json.dumps({"health": health, "counts": doc["counts"]}, indent=2))
    return 0


TRACKER_URL = "https://claude.ai/artifact/4DZuEfmBejjTNLyimLxYv7"


def render_html(doc: dict) -> str:
    """A small status page only. The Engage RFP tracker is the one place people work from."""
    esc = lambda s: (str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))
    def page_list(h):
        return "" if not h.get("pages") else "<ul>" + "".join(
            f"<li>{esc(p['name'])}: {esc(p['status'])} ({p['kept']} kept of {p['items']}; {p['closed']} closed) {esc(p['note'])}</li>"
            for p in h["pages"]) + "</ul>"
    health = "".join(f"<li>{esc(h['source'])}: {esc(h['status'])} ({h['kept']} kept of {h['items']}) {esc(h['note'])}{page_list(h)}</li>" for h in doc["source_health"])
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Engage collector status</title><meta name="robots" content="noindex">
<style>body{{font:15px/1.5 system-ui,sans-serif;margin:16px;max-width:760px}}</style></head>
<body><h1>Engage RFP collector: status</h1>
<p><strong>This is not a tracker.</strong> It is the morning feed that Claude's RFP Finder reads. All work happens in the
<a href="{TRACKER_URL}">Engage RFP tracker</a>.</p>
<p>Last run {esc(doc['generated_at'])} (UTC): {doc['counts']['published']} leads in the feed, {doc['counts']['new_today']} new.
Feed file: <a href="leads.json">leads.json</a>.</p>
<h2>Sources</h2><ul>{health}</ul></body></html>"""


if __name__ == "__main__":
    sys.exit(main())
