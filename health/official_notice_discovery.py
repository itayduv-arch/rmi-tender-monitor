#!/usr/bin/env python3
"""Discover official surgical-allocation notices even when gov.il HTML is blocked.

Independent search/index and public reader paths discover leads ONLY. A document is
verified only after successfully retrieving a valid PDF directly from www.gov.il.
This is NOT full government-publication coverage, and cannot fix a 403 on gov.il.
"""
from __future__ import annotations

import hashlib
import html
import io
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, unquote, urlparse
from xml.etree import ElementTree as ET

import requests
from pypdf import PdfReader

from deadline_signals import extract_deadline_leads

ROOT = Path(__file__).resolve().parent / "state"
ROOT.mkdir(exist_ok=True)
REPORT_PATH = ROOT / "official_notice_discovery.json"
SNAPSHOT_PATH = ROOT / "official_notice_discovery_seen.json"
OFFICIAL = "https://www.gov.il/he/pages/competitive-procedure-surgical-positions-northern-district"
PDF = "https://www.gov.il/BlobFolder/publicsharing/competitive-procedure-surgical-positions-northern-district/he/files_invitation-to-tender_competitive-procedure-surgical-positions-northern-district.pdf"
PUBLICATION_DOCUMENT_PREFIX = PDF.rsplit("/", 1)[0] + "/"
ATTACHMENT_URLS = (
    PUBLICATION_DOCUMENT_PREFIX + "files_invitation-to-tender_competitive-procedure-surgical-positions-northern-district-%20faq.pdf",
    PUBLICATION_DOCUMENT_PREFIX + "files_invitation-to-tender_cfb-072006-a.xlsx",
    PUBLICATION_DOCUMENT_PREFIX + "files_invitation-to-tender_cfb-072006-b.xlsx",
)
KEYWORDS = ("כירורג", "בינוני", "הקצאה", "עמדות ניתוח", "surgical-positions", "competitive-procedure", "הבהרות")
QUERIES = [
    'site:gov.il "competitive-procedure-surgical-positions-northern-district"',
    'site:gov.il/BlobFolder "עמדות כירורגיות בינוניות" "צפון"',
    'site:gov.il "ועדת ההקצאה" "כירורגיה בינונית" "2026"',
]
SOURCES = [
    ("public-reader", "https://r.jina.ai/" + OFFICIAL),
    ("bing-rss", "https://www.bing.com/search?format=rss&q=" + quote(QUERIES[0])),
    ("bing-rss-broad", "https://www.bing.com/search?format=rss&q=" + quote(QUERIES[2])),
    ("google-search", "https://www.google.com/search?q=" + quote(QUERIES[0]) + "&hl=he&num=30"),
    ("google-search-broad", "https://www.google.com/search?q=" + quote(QUERIES[1]) + "&hl=he&num=30"),
    ("google-news-rss", "https://news.google.com/rss/search?q=" + quote(QUERIES[2]) + "&hl=he&gl=IL&ceid=IL:he"),
]
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; PublicOfficialNoticeDiscovery/1.0)",
           "Accept-Language": "he-IL,he;q=0.9,en-US;q=0.8"}
s = requests.Session()
s.headers.update(HEADERS)


def load(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def clean_url(u):
    u = html.unescape(unquote(u).replace("\\/", "/")).strip().strip("<>[]()\"'.,")
    u = u.split("#")[0]
    if u.startswith("//www.gov.il/"):
        u = "https:" + u
    if not u.startswith("https://www.gov.il/"):
        return None
    host = urlparse(u).hostname
    if host != "www.gov.il":
        return None
    return u[:700].replace(" ", "%20")


def links_from_text(source):
    # All output is treated as third-party indexing until original gov.il PDF is retrieved.
    result = set()
    source = html.unescape(source.replace("\\/", "/"))
    for raw in re.findall(r"https?://(?:www\.)?gov\.il/[^\s<>'\"\)\]]+", source, re.I):
        u = clean_url(raw)
        if u:
            result.add(u)
    for raw in re.findall(r"(?:https?%3A%2F%2F(?:www%2E)?gov%2Eil%2F)[^\s<>'\"&]+", source, re.I):
        u = clean_url(raw)
        if u:
            result.add(u)
    return result


out = {"checked_at_utc": datetime.now(timezone.utc).isoformat(),
       "official_page": OFFICIAL, "known_official_pdf": PDF,
       "source_statuses": [], "candidate_official_urls": [],
       "verified_official_pdfs": [], "new_candidate_urls": [],
       "new_verified_pdf_hashes": [],
       "publication_page_directly_accessible": False,
       "coverage_complete": False,
       "provenance_warning": "Public reader/search results are discovery-only. Official PDF must download successfully from www.gov.il to count as verified."}
candidates = {OFFICIAL, PDF, *ATTACHMENT_URLS}
for kind, url in SOURCES:
    item = {"source": kind, "url": url, "official_source": False}
    try:
        headers = {"X-With-Links-Summary": "all"} if kind == "public-reader" else None
        r = s.get(url, headers=headers, timeout=23, allow_redirects=True)
        if kind == "public-reader":
            item["reader_links_summary_http_status"] = r.status_code
            if r.status_code == 401:
                r = s.get(url, timeout=23, allow_redirects=True)
        item["http_status"] = r.status_code
        item["bytes"] = len(r.content)
        item["content_type"] = r.headers.get("content-type", "")[:100]
        if r.status_code == 200 and len(r.content) < 6_000_000:
            body = r.text
            if kind == "public-reader":
                item["reader_full_text"] = body[:26000]
                item["reader_content_sha256"] = hashlib.sha256(body.encode("utf-8")).hexdigest()
                item["reader_is_third_party_only"] = True
            parsed = links_from_text(body)
            candidates.update(parsed)
            item["indexed_official_urls"] = len(parsed)
            item["contains_known_notice_slug"] = "competitive-procedure-surgical-positions-northern-district" in body
            item["mentions_operative_terms"] = any(w in body for w in KEYWORDS)
            item["short_excerpt"] = re.sub(r"\s+", " ", body[:1800])[:650]
        else:
            item["error"] = "Non-200 or implausibly large response"
    except Exception as e:
        item["error"] = type(e).__name__ + ": " + str(e)[:170]
    out["source_statuses"].append(item)

# Check candidate PDF links via the ORIGINAL official host.
# Reader/index metadata never substitutes for an original signed PDF.
filter_urls = [u for u in candidates if
               u == PDF or
               ("gov.il/BlobFolder/" in u and ".pdf" in u.lower() and
                any(k in u.lower() for k in ("surgic", "competitive", "hirurg", "chirurg", "northern")))]
filter_urls.sort(key=lambda url: (url != PDF, not url.startswith(PUBLICATION_DOCUMENT_PREFIX), url))
for url in filter_urls[:8]:
    d = {"url": url, "official_source": True, "pdf_verified": False}
    try:
        r = s.get(url, timeout=35, stream=True)
        d["http_status"] = r.status_code
        if r.status_code != 200:
            continue
        raw = bytearray()
        for chunk in r.iter_content(65536):
            raw.extend(chunk)
            if len(raw) > 12_000_000:
                raise ValueError("PDF too large")
        if not raw[:5] == b"%PDF-":
            raise ValueError("Original server did not return a PDF")
        pdf = PdfReader(io.BytesIO(raw))
        d["sha256"] = hashlib.sha256(raw).hexdigest()
        d["pages"] = len(pdf.pages)
        text = "\n".join((p.extract_text() or "") for p in pdf.pages[:4])
        d["has_relevant_text"] = any(w in text for w in ("כירורג", "כירורגיה", "תואירוגירכ", "הקצאה", "האצקה"))
        d["pdf_verified"] = bool(len(pdf.pages) and len(text)>200)
    except Exception as e:
        d["error"] = type(e).__name__ + ": " + str(e)[:140]
    finally:
        out["verified_official_pdfs"].append(d)

known = load(SNAPSHOT_PATH)
seen_urls = {clean_url(url) or url for url in known.get("seen_urls", [])}
seen_hashes = set(known.get("seen_sha256", []))
new_candidates = sorted(candidates - seen_urls)
new_hashes = [x for x in out["verified_official_pdfs"]
              if x.get("pdf_verified") and x.get("sha256") not in seen_hashes]
out["candidate_official_urls"] = sorted(candidates)
out["new_candidate_urls"] = new_candidates
out["new_verified_pdf_hashes"] = [{"url":x["url"],"sha256":x["sha256"]} for x in new_hashes]
out["first_run_baseline_created"] = not bool(known)
out["attention_required"] = bool((new_candidates or new_hashes) and bool(known))
out["source_index_coverage_proven"] = False
reader = next((x for x in out["source_statuses"] if x["source"] == "public-reader"), {})
reader_hash = reader.get("reader_content_sha256")
out["third_party_reader_accessible"] = reader.get("http_status") == 200 and bool(reader.get("reader_full_text"))
out["reader_content_changed_since_previous_check_unverified"] = bool(known.get("reader_sha256") and reader_hash and reader_hash != known["reader_sha256"])
if out["reader_content_changed_since_previous_check_unverified"]:
    out["attention_required"] = True

# A known secondary listing provides an independent deadline-change *lead*.
# It is never authority for acceptance/closure; official PDFs and notice govern.
SECONDARY_TENDER_URL = "https://michraz360.co.il/michraz/42LGVSPi3O1"
BASELINE_OFFICIAL_PDF_SHA256 = "77839f978d7a256507edc3b4392ade6d6e38303ff26bae63461fc84ea0a9829e"
BASELINE_OFFICIAL_DEADLINE = "2026-12-16"
secondary = {"url": SECONDARY_TENDER_URL, "official_source": False,
             "source_accessible": False, "official_deadline_verified": False,
             "baseline_official_deadline": BASELINE_OFFICIAL_DEADLINE,
             "date_leads": [], "new_conflicting_dates": [], "requires_official_confirmation": True}
# Direct access is preferred. Public readers/search are fallback discovery only,
# and can be stale; neither is authoritative for a submission deadline.
secondary["source_attempts"] = []
secondary["page_parsed"] = False
for source_kind, source_url in (
    ("direct", SECONDARY_TENDER_URL),
    ("public-reader", "https://r.jina.ai/" + SECONDARY_TENDER_URL),
):
    attempt = {"source": source_kind, "url": source_url, "official": False}
    try:
        response = s.get(source_url, timeout=20, allow_redirects=True)
        attempt["http_status"] = response.status_code
        host = urlparse(response.url).hostname
        expected_host = "michraz360.co.il" if source_kind == "direct" else "r.jina.ai"
        readable = response.status_code == 200 and host == expected_host and len(response.content) < 2_000_000
        attempt["readable"] = readable
        if source_kind == "direct":
            secondary["http_status"] = response.status_code
            secondary["source_accessible"] = readable
        else:
            secondary["public_reader_accessible"] = readable
        if readable:
            parsed_secondary = extract_deadline_leads(response.text)
            if parsed_secondary["title_matched"]:
                secondary.update(parsed_secondary)
                secondary["page_parsed"] = True
                secondary["extraction_route"] = source_kind
    except requests.RequestException as exc:
        attempt["error"] = type(exc).__name__ + ": " + str(exc)[:140]
    secondary["source_attempts"].append(attempt)
    if secondary["page_parsed"]:
        break

# A targeted result for this exact tender can provide an additional *lead*
# if both the origin and the reader are blocked. Never trust broader RSS items.
if not secondary["page_parsed"]:
    query = 'site:michraz360.co.il/michraz/42LGVSPi3O1 "הליך הקצאה"'
    rss_url = "https://www.bing.com/search?format=rss&q=" + quote(query)
    attempt = {"source": "targeted-rss", "url": rss_url, "official": False}
    try:
        rss = s.get(rss_url, timeout=15)
        attempt["http_status"] = rss.status_code
        if rss.status_code == 200 and len(rss.content) < 600_000:
            for item in ET.fromstring(rss.content).findall(".//item"):
                link = item.findtext("link") or ""
                parsed_link = urlparse(link)
                if parsed_link.hostname != "michraz360.co.il" or parsed_link.path != "/michraz/42LGVSPi3O1":
                    continue
                snippet = "<h1>" + html.escape(item.findtext("title") or "") + "</h1><p>" + html.escape(item.findtext("description") or "") + "</p>"
                parsed_secondary = extract_deadline_leads(snippet)
                if parsed_secondary["title_matched"]:
                    secondary.update(parsed_secondary)
                    secondary["page_parsed"] = True
                    secondary["extraction_route"] = "targeted-rss"
                    break
    except (requests.RequestException, ET.ParseError) as exc:
        attempt["error"] = type(exc).__name__ + ": " + str(exc)[:140]
    secondary["source_attempts"].append(attempt)
if not secondary["page_parsed"]:
    secondary["error"] = "No readable, matching secondary-tender page found; official status remains unknown"

# The baseline applies only if the *same original government PDF* was
# successfully retrieved. A changed PDF needs a fresh document-level review.
official_pdf = next((d for d in out["verified_official_pdfs"]
                     if d["url"] == PDF and d.get("pdf_verified")), {})
secondary["baseline_pdf_unchanged"] = official_pdf.get("sha256") == BASELINE_OFFICIAL_PDF_SHA256
conflicts = sorted({d["date"] for d in secondary["date_leads"]
                    if d["date"] != BASELINE_OFFICIAL_DEADLINE}) if secondary["baseline_pdf_unchanged"] else []
previous_conflicts = set(known.get("secondary_conflicting_dates_seen", []))
secondary["conflicting_with_unchanged_official_pdf"] = conflicts
secondary["new_conflicting_dates"] = sorted(set(conflicts) - previous_conflicts)
secondary["attention_required"] = bool(secondary["new_conflicting_dates"])
if secondary["attention_required"]:
    out["attention_required"] = True
out["secondary_deadline_signal"] = secondary

save(REPORT_PATH, out)
save(SNAPSHOT_PATH, {
    "last_checked_at_utc": out["checked_at_utc"],
    "seen_urls": sorted(seen_urls | candidates),
    "seen_sha256": sorted(seen_hashes | {x["sha256"] for x in out["verified_official_pdfs"] if x.get("pdf_verified")}),
    "reader_sha256": reader_hash or known.get("reader_sha256"),
    "secondary_conflicting_dates_seen": sorted(previous_conflicts | set(conflicts)),
})
print(json.dumps({"checked_at_utc":out["checked_at_utc"],
                  "sources":[(x["source"],x.get("http_status"),x.get("indexed_official_urls"),x.get("error"))
                             for x in out["source_statuses"]],
                  "official_candidates":len(out["candidate_official_urls"]),
                  "verified_pdfs":len([x for x in out["verified_official_pdfs"] if x["pdf_verified"]]),
                  "new_url_count":len(new_candidates),"attention_required":out["attention_required"],
                  "coverage_complete":False},ensure_ascii=False))
