# Engage RFP lead collector

Gathers tender leads and early signals for Engage by Disrupt every morning and publishes one list:

- **Machine-readable:** `docs/leads.json` (GitHub Pages: `https://hpal09.github.io/rfp-tracker/leads.json`)
- **Status page:** `docs/index.html` (same site). Not a tracker: people work only in the Engage RFP tracker (https://claude.ai/artifact/4DZuEfmBejjTNLyimLxYv7)

Claude's scheduled RFP runs read `leads.json`, treat every item as a **lead only**, and verify it on the buyer's official page before anything reaches the Engage RFP tracker's Pipeline.

## Sources

Only sources that passed a live test are kept (review of 16 Dec 2026; evidence in `HANDOFF.md`).

| Source | What | Needs |
|---|---|---|
| SAM.gov API | All new US federal notices (read in pages of 1000, filtered here by keyword; NAICS 541430 kept too). A personal key allows ~10 calls a day, so `max_calls` is 5; one retry after a timeout | Free API key as repo secret `SAM_API_KEY` (SAM.gov > Account Details > API Key) |
| Public bid pages | 26 pages in `config.yaml`: GETS NZ (current and future), Buying for Victoria, ACT, NT and Tasmania government tender lists, and target buyers' own bids pages. One lead per table row or list item; closed rows skipped by their closing date; optional `link_pattern` and `key` per page; per-page counts in the status | Nothing; add pages in `config.yaml` (check robots.txt, never a login portal) |

Removed after testing: Grants.gov (lists funding programmes, never a buyer's project), Legistar, NSW eTendering and AusTender (HTTP 403), OpenGov (login portal), RSS (no feed that adds anything).
Login-only portals (Bonfire, BidNet, TenderLink, VendorPanel, Jaggaer, OpenGov and others) are **not** scraped. They reach us through their own email alerts and the Claude runs.

## House rules
Official APIs and feeds and public pages only; robots.txt is checked for every page or feed that isn't an API; at most one request per second per site; an honest user agent; never log in or get around a block.

## Run locally
```
pip install -r requirements.txt
python -m pytest -q
python -m collector.collect --dry-run
```

Edit keywords, exclusions and sources in `config.yaml`. The schedule is in `.github/workflows/collect.yml` (cron 6:15 am Sydney; GitHub often starts it hours late).

## One-off SAM.gov check
Actions > Collect RFP leads > Run workflow, then fill in `sam_days_back` (e.g. 364) and `sam_title` (e.g. wayfinding). This uses one or two API calls and adds any still-open matches to the list. Manual runs skip SAM.gov unless one of these inputs or `include_sam` is set.
