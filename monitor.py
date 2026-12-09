#!/usr/bin/env python3
"""Daily, read-only RMI API monitoring. Only apps.land.gov.il is an authority."""
from __future__ import annotations
import hashlib
import io
import json
import os
import sys
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.parse import urlparse
import requests
from pypdf import PdfReader

ROOT = "https://apps.land.gov.il"
BASE = ROOT + "/MichrazimSite/"
API = BASE + "api/"
WATCH = {"470/2025": "הוד השרון", "182/2025": "גנות", "149/2025": "צופית", "112/2026": "כפר טרומן"}
# Location code lists help to discover candidates, not establish tender status.
# Confirm every potential tender from official RMI details before notifying users.
LOCATION_CODES = {
    "סביון": 587, "כפר מעש": 230, "מגשימים": 722, "גת רימון": 128,
    "בני עטרות": 448, "כפר סירקין": 249, "מזור": 606,
    "נופך": 257, "רינתיה": 616, "גבעת חן": 207,
    "ירקונה": 183, "רמות השבים": 206,
    "רשפון": 247, "כפר שמריהו": 267,
    "חמד": 801, "משמר השבעה": 729, "ניר צבי": 331,
    "טירת יהודה": 663,
    # Municipality codes confirmed from recent official RMI tender detail responses.
    "כפר טרומן": 673, "בית עובד": 202, "אבן יהודה": 182,
    "משמר איילון": 670,
    # CBS official locality-code list; discovery leads only until matched in
    # RMI's own tender details (not authority on tender status or eligibility).
    "בית נחמיה": 784, "גינתון": 863, "בית חנן": 159,
    "כפר דניאל": 707,
}

# Places awaiting a directly verified municipality code. Match locality names in
# official search fields, and keep them as review candidates (not a complete scan).
LOCATION_NAME_ALIASES = {
    "גני יהודה": ("גני יהודה", "גני-יהודה", "סביון-גני יהודה", "גנות יכין"),
    "נוף ים": ("נוף ים", "נוף-ים", "נוף־ים"),
    "הרצליה פיתוח": ("הרצליה פיתוח", "הרצליה-פיתוח"),
    "הרצליה ב׳": ("הרצליה ב׳", "הרצליה ב\u0027", "הרצליה ב"),
    "אפולוניה": ("אפולוניה", "תעש נוף ים", "תע״ש נוף ים"),
    "ארסוף": ("ארסוף",),
    "בית נחמיה": ("בית נחמיה",),
    "גינתון": ("גינתון",),
    "בית חנן": ("בית חנן",),
    "כפר דניאל": ("כפר דניאל",),
    "משמר איילון": ("משמר איילון", "משמר אילון"),
}
LOCATION_TEXT_FIELDS = (
    "Shchuna", "Yishuv", "Yeshuv", "ShmYeshuv",
    "MichrazDescription", "Teur", "ShmMichraz", "ShemShchuna",
)

STATE = Path("state/latest.json")
ARTIFACT = Path("reports/latest-run.json")
DOCUMENT_FIELDS = ("RowID", "DocName", "Teur", "UpdateDate", "PirsumType", "MahutMismachID", "FileType")
DETAIL_FIELDS = (
    "MichrazID", "MichrazName", "PirsumDate", "PtichaDate", "SgiraDate",
    "UpdateDate", "StatusMichraz", "StatusMichrazMurchav", "ReadyForHagasha",
    "YechidotDiur", "KodYeudMichraz", "KodYeshuv", "Shchuna", "Uchlusiyot",
    "HagashaMekuvenet", "MechirSafMichraz", "SchumArvut", "SchumHishtatfut",
    "MichrazFullDocument", "KhalYaadRashi", "MaxToWin", "MatziaCanLimit",
)
REQUEST_TIMEOUT = 40
LAST_RUN_REPORT_VERSION = 3

def tender_id(number: str) -> int:
    n, year = number.split("/")
    return int(year) * 10000 + int(n)

def digest(obj: object) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()

def official_request(session: requests.Session, method: str, url: str, **kwargs) -> requests.Response:
    """Read-only RMI endpoint with bounded retries for transient access failures.

    Keep identity, host and redirect checks on every attempt. HTTP 401/403 or
    non-RMI redirects are never retried or bypassed.
    """
    if urlparse(url).hostname != "apps.land.gov.il":
        raise ValueError("Refusing non-RMI URL")
    for attempt in range(3):
        try:
            response = session.request(method, url, timeout=REQUEST_TIMEOUT,
                                       allow_redirects=False, **kwargs)
        except (requests.Timeout, requests.ConnectionError):
            if attempt == 2:
                raise
            time.sleep(attempt + 1)
            continue
        if response.is_redirect or response.is_permanent_redirect:
            raise RuntimeError("Official RMI API unexpectedly redirected")
        if urlparse(response.url).hostname != "apps.land.gov.il":
            raise RuntimeError("Response URL was not on apps.land.gov.il")
        if response.status_code in (429, 500, 502, 503, 504) and attempt < 2:
            response.close()
            time.sleep(attempt + 1)
            continue
        response.raise_for_status()
        return response
    raise RuntimeError("RMI request retries exhausted")

def parse_api(r: requests.Response) -> object:
    v = r.json()
    if v is None:
        raise ValueError("Official RMI API returned null")
    return v

def flatten_search(v: object) -> list[dict]:
    if isinstance(v, list):
        return [x for x in v if isinstance(x, dict)]
    if isinstance(v, dict):
        for key in ("results", "Results", "data", "Data", "Items", "items"):
            if isinstance(v.get(key), list):
                return [x for x in v[key] if isinstance(x, dict)]
    raise ValueError("Unrecognized official search response shape")

def normalize_doc(d: dict) -> dict:
    return {key: d.get(key) for key in DOCUMENT_FIELDS}

def normalize_tender(raw: dict, number: str, city: str) -> dict:
    if raw.get("MichrazID") != tender_id(number) or raw.get("MichrazName") != number:
        raise ValueError(f"RMI returned wrong identity for {number}")
    result = {key: raw.get(key) for key in DETAIL_FIELDS}
    result["location_label"] = city
    result["official_url"] = BASE + "#/michraz/" + str(tender_id(number))
    message = raw.get("MessageDetails") or {}
    result["official_message"] = message.get("messageText") if isinstance(message, dict) else None
    docs = raw.get("MichrazDocList") or []
    result["documents"] = sorted([normalize_doc(d) for d in docs if isinstance(d, dict)], key=lambda x: x.get("RowID") or 0)
    result["document_count"] = len(result["documents"])
    # Definitively closed/not yet open from explicit RMI message; do not invent open status
    note = result["official_message"] or ""
    if any(word in note for word in ("טרם נפתח", "אינו פתוח", "לא ניתן להגיש", "נסגר", "בוטל")):
        result["submission_state"] = "not_open_according_to_official_message"
    elif raw.get("ReadyForHagasha") is True and raw.get("HagashaMekuvenet") is True:
        result["submission_state"] = "likely_open_requires_form_confirmation"
    else:
        result["submission_state"] = "unverified"
    result["fingerprint"] = digest({key: val for key, val in result.items() if key != "fingerprint"})
    return result

def collect_official_pdfs(session: requests.Session, raw: dict) -> tuple[dict, list[dict]]:
    """Download public documents using the exact official site's POST schema."""
    id_ = raw["MichrazID"]
    objects = [("full_publication", raw.get("MichrazFullDocument"))]
    objects += [(str(doc.get("RowID")), doc) for doc in (raw.get("MichrazDocList") or []) if isinstance(doc, dict)]
    verified: dict = {}
    errors: list[dict] = []
    for key, doc in objects:
        if not isinstance(doc, dict):
            continue
        if doc.get("MichrazID") != id_:
            errors.append({"key": key, "problem": "Document belonged to unexpected tender"})
            continue
        try:
            res = official_request(session, "POST", API + "MichrazDetailsApi/GetFileContent", json=doc)
            if not res.content.startswith(b"%PDF"):
                raise ValueError(f"RMI document response was not a PDF; HTTP {res.status_code}")
            if len(res.content) > 40_000_000:
                raise ValueError("Unexpectedly large PDF; manual review needed")
            entry = {"sha256": hashlib.sha256(res.content).hexdigest(), "bytes": len(res.content),
                     "document_title": doc.get("Teur") or doc.get("DocName"),
                     "document_update_date": doc.get("UpdateDate")}
            # Extracted text is just a clue. Scanned or RTL-heavy documents need manual visual review.
            try:
                reader = PdfReader(io.BytesIO(res.content))
                entry["pages"] = len(reader.pages)
                samples = []
                for p in reader.pages[:min(len(reader.pages), 8)]:
                    if sum(len(t) for t in samples) > 3500:
                        break
                    samples.append(p.extract_text() or "")
                entry["text_excerpt_unreviewed"] = " ".join(samples)[:3500]
                entry["text_extraction_succeeded"] = bool(entry["text_excerpt_unreviewed"].strip())
                # Save original public tender booklet and page-level text for manual review.
                # Never treat extracted text as verified eligibility or pricing.
                if "חוברת" in str(doc.get("Teur") or doc.get("DocName") or ""):
                    folder = Path("reports/booklets") / str(id_)
                    folder.mkdir(parents=True, exist_ok=True)
                    stem = str(int(doc.get("RowID")))
                    (folder / (stem + ".pdf")).write_bytes(res.content)
                    pages = [{"page": i + 1, "text": p.extract_text() or ""}
                             for i, p in enumerate(reader.pages)]
                    (folder / (stem + ".json")).write_text(
                        json.dumps(pages, ensure_ascii=False, indent=2), encoding="utf-8")
                    entry["booklet_artifact_path"] = f"booklets/{id_}/{stem}.pdf"
                    entry["booklet_text_artifact_path"] = f"booklets/{id_}/{stem}.json"
                    # Keep a bounded relevant-page excerpt in the accessible snapshot.
                    terms = ("ערבות", "פיתוח", "מילואים", "חסר דיור", "חסרי דיור",
                             "מחיר", "מגרש", "זכאות", "הרשמה", "הגרלה", "הנחה")
                    selected = [p for p in pages if any(t in p["text"] or t[::-1] in p["text"] for t in terms)]
                    review = []
                    budget = 35000
                    for p in selected:
                        if budget <= 0:
                            break
                        chunk = p["text"][:min(3500, budget)]
                        review.append({"page": p["page"], "text": chunk})
                        budget -= len(chunk)
                    entry["booklet_review_pages_unverified"] = review
                    entry["booklet_text_pages"] = len(pages)
                    entry["booklet_review_pages_omitted"] = len(selected) - len(review)

            except Exception as error:
                entry["text_extraction_succeeded"] = False
                entry["text_extraction_error"] = type(error).__name__
            verified[key] = entry
        except Exception as ex:
            errors.append({"key": key, "document": doc.get("DocName"), "problem": f"{type(ex).__name__}: {str(ex)[:220]}"})
        time.sleep(0.15)
    return verified, errors


def compare(previous: dict | None, current: dict, label: str) -> list[dict]:
    if previous is None:
        return []  # First successful observation establishes a baseline, not a change event.
    changed = []
    for key in sorted(set(previous) | set(current)):
        if key in ("fingerprint", "official_url", "location_label", "pdf_errors", "pdf_count_expected", "pdf_count_verified"):
            continue
        if key.startswith('browser_'):
            continue
        if previous.get(key) != current.get(key):
            if key == "pdf_checks":
                # A transient network error must not be mistaken for a changed document.
                older, newer = previous.get("pdf_checks") or {}, current.get("pdf_checks") or {}
                for identifier in sorted(older.keys() & newer.keys()):
                    if older[identifier].get("sha256") != newer[identifier].get("sha256"):
                        changed.append({"tender": label, "field": "pdf_document_content_sha256",
                                        "document_key": identifier,
                                        "previous_hash": older[identifier].get("sha256"),
                                        "current_hash": newer[identifier].get("sha256")})
            elif key == "documents":
                before = {str(d.get("RowID")): d for d in previous.get("documents", [])}
                after = {str(d.get("RowID")): d for d in current.get("documents", [])}
                changed.append({"tender": label, "field": "documents", "added": [v for k, v in after.items() if k not in before], "removed": [v for k, v in before.items() if k not in after], "modified": [after[k] for k in after.keys() & before.keys() if after[k] != before[k]]})
            elif key not in ("document_count",):
                changed.append({"tender": label, "field": key, "previous": previous.get(key), "current": current.get(key)})
    return changed

def normalize_neighborhood(v: object) -> str:
    # Include historical spellings for the Kfar Azar area, e.g. "גני אז״ר".
    return (str(v or "").lower().replace('"',"").replace("״","")
            .replace("׳","").replace("'","").replace("-","")
            .replace(" ","").replace("־",""))


def is_kfar_azar_neighborhood(name: object) -> bool:
    value=normalize_neighborhood(name)
    return any(term in value for term in ("כפראזר", "גניאזר"))


def discover(items: list[dict], prev: dict | None) -> dict:
    """Search direct municipality aliases and broader Ramat Gan as a review-only pool."""
    candidates = {city: [] for city in (*LOCATION_CODES, *LOCATION_NAME_ALIASES)}
    candidates["כפר אז״ר"]=[]
    ramat_gan_review=[]
    herzliya_review=[]
    for row in items:
        purpose=row.get("KodYeudMichraz")
        code=str(row.get("KodYeshuv") or "")
        name=row.get("Shchuna")
        if code=="8600" and purpose in (1,2):
            ramat_gan_review.append(row)
        if code=="6400" and purpose in (1,2):
            herzliya_review.append(row)
        # Even historical Kfar Azar records may be in 'mixed use' categories:
        # only their original official RMI details can confirm residential relevance.
        if is_kfar_azar_neighborhood(name) and (code=="8600" or not code):
            candidates["כפר אז״ר"].append(row)
        if purpose not in (1,2):
            continue
        for city, location_code in LOCATION_CODES.items():
            if code==str(location_code):
                candidates[city].append(row)
        # Name matches are discovery clues only, never proof of location or
        # eligibility. Some RMI rows omit settlement name or use district codes.
        normalized_fields = [
            normalize_neighborhood(row.get(field))
            for field in LOCATION_TEXT_FIELDS
            if row.get(field)
        ]
        for city, aliases in LOCATION_NAME_ALIASES.items():
            if any(normalize_neighborhood(alias) in value
                   for alias in aliases for value in normalized_fields):
                if row not in candidates[city]:
                    candidates[city].append(row)

    def pack(rec: dict) -> dict:
        return {k: rec.get(k) for k in (
            "MichrazID","MichrazName","Shchuna","KodYeshuv","KodYeudMichraz",
            "PirsumDate","SgiraDate","PublishedChoveret","PtichaDate",
        )}

    selected={}
    for city, records in candidates.items():
        latest=sorted(records,key=lambda x:str(x.get("PirsumDate") or ""),reverse=True)[:40]
        selected[city]=[pack(rec) for rec in latest]
    review=sorted(ramat_gan_review,key=lambda x:str(x.get("PirsumDate") or ""),reverse=True)[:50]
    return {
        "candidates":selected,
        "candidate_count":{k:len(v) for k,v in candidates.items()},
        "municipality_review": {
            "municipality": "רמת גן",
            "code":8600,
            "purpose":"Review unlabeled residential tenders whose location could be in Kfar Azar; do not notify as Kfar Azar without official geographic match.",
            "residential_candidates": [pack(rec) for rec in review],
            "total_municipality_residential":len(ramat_gan_review),
        },
        "herzliya_municipality_review": {
            "municipality": "הרצליה",
            "code": 6400,
            "purpose": "Review-only municipality pool; locality code is a discovery clue, not proof of Nof Yam or private self-build eligibility.",
            "residential_candidates": [pack(rec) for rec in sorted(herzliya_review,key=lambda x:str(x.get("PirsumDate") or ""),reverse=True)[:50]],
            "total_municipality_residential": len(herzliya_review),
        },
        "coverage_warning": (
            "Kfar Azar belongs to Ramat Gan; aliases גני אזר/גני אז״ר are included, "
            "and broader Ramat Gan residential entries are reviewed separately. "
            "Ganei Yehuda name matches are reviewed separately and all Savyon code 587 residential rows remain in the Savyon review pool. "
            "Nof Yam and nearby name matches are separate from the Herzliya municipality review pool (code 6400 is a discovery clue). "
            "A record without a locality label may require parcel/map confirmation; "
            "zero verified entries does not prove no tender exists. "
            "CBS locality codes and name aliases for newly watched villages are discovery "
            "clues; confirm with RMI tender details and never treat a zero count as exhaustive."
        )
    }

def main() -> int:
    old = None
    if STATE.exists():
        try:
            old = json.loads(STATE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            old = None
    checked = datetime.now(timezone.utc).isoformat()
    out: dict = {"schema_version": LAST_RUN_REPORT_VERSION, "checked_at_utc": checked,
                 "source_host": "apps.land.gov.il", "api_base": API, "status": "ok",
                 "tenders": {}, "discovery": None, "changes": [], "errors": [],
                 "notes": ["No submission-open claim without direct official confirmation of an active application form.",
                           "A newly detected tender is a candidate until its official details have been verified."]}
    session = requests.Session()
    session.headers.update({"User-Agent": "RMI-Tender-Monitor/1.0", "Accept": "application/json, text/plain, */*",
                            "Content-Type": "application/json", "Origin": ROOT, "Referer": BASE})
    try:
        search = parse_api(official_request(session, "POST", API+"SearchApi/Search",
                                            json={"ActiveQuickSearch": False, "ActiveMichraz": False}))
        items = flatten_search(search)
        if len(items) < 100:
            raise ValueError(f"Unexpectedly small search response: {len(items)}")
        out["search_rows"] = len(items)
        out["discovery"] = discover(items, old.get("discovery") if old else None)
        past_candidates = (old or {}).get("discovery", {}).get("candidates", {})
        if not isinstance(past_candidates, dict):
            past_candidates = {}
        for city, candidates in out["discovery"]["candidates"].items():
            before_ids = {x.get("MichrazID") for x in past_candidates.get(city, [])}
            if old is not None and city in past_candidates:
                last_checked = old.get("checked_at_utc")
                for item in candidates:
                    if item.get("MichrazID") in before_ids:
                        continue
                    try:
                        publication = datetime.fromisoformat(item.get("PirsumDate") or "")
                        last = datetime.fromisoformat(last_checked)
                        # Introducing a historical neighborhood alias must not create fake new-tender alerts.
                        # Allow a week for publication/indexing delays.
                        if publication < last - timedelta(days=7):
                            continue
                    except (TypeError, ValueError):
                        continue
                    out["changes"].append({"tender": item.get("MichrazName"), "city": city, "field": "new_location_candidate_unverified", "official_candidate": item})
    except Exception as exc:
        out["errors"].append({"part": "all_tenders_search", "type": type(exc).__name__, "message": str(exc)[:400]})
        out["status"] = "partial"
    for number, city in WATCH.items():
        try:
            raw = parse_api(official_request(session, "GET", API+"MichrazDetailsApi/Get",
                                             params={"michrazID": tender_id(number)}))
            if not isinstance(raw, dict):
                raise ValueError("Tender detail response is not an object")
            tender = normalize_tender(raw, number, city)
            pdf, pdf_errors = collect_official_pdfs(session, raw)
            tender["pdf_checks"] = pdf
            tender["pdf_errors"] = pdf_errors
            tender["pdf_count_expected"] = len(raw.get("MichrazDocList") or []) + (1 if raw.get("MichrazFullDocument") else 0)
            tender["pdf_count_verified"] = len(pdf)
            out["tenders"][number] = tender
            old_tender = (old or {}).get("tenders", {}).get(number)
            out["changes"].extend(compare(old_tender, tender, number))
            time.sleep(0.5)
        except Exception as exc:
            out["status"] = "partial"
            out["errors"].append({"part": f"tender:{number}", "type": type(exc).__name__, "message": str(exc)[:400]})
    if not out["tenders"]:
        out["status"] = "failed"
    out["pdf_complete"] = len(out["tenders"]) == len(WATCH) and all(
        t["pdf_count_verified"] == t["pdf_count_expected"] for t in out["tenders"].values())
    if out["status"] == "ok":
        out["verified_coverage"] = "All named tender detail endpoints and complete RMI search were readable."
    else:
        out["verified_coverage"] = "Partial/failed official access; do not assume missing tender status is unchanged."
    out["changes_count"] = len(out["changes"])
    ARTIFACT.parent.mkdir(parents=True, exist_ok=True)
    STATE.parent.mkdir(parents=True, exist_ok=True)
    ARTIFACT.write_text(json.dumps(out, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    # Do not overwrite latest good data with partial results; failed runs still have downloadable artifacts.
    if out["status"] == "ok":
        STATE.write_text(json.dumps(out, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    print("OFFICIAL RMI CHECK", json.dumps({
        "checked_at_utc": checked, "status": out["status"], "search_rows": out.get("search_rows"),
        "tenders": {k: {"submission": v["submission_state"], "next_open": v.get("PtichaDate"), "close": v.get("SgiraDate"), "documents": v.get("document_count")} for k,v in out["tenders"].items()},
        "location_candidates": (out.get("discovery") or {}).get("candidate_count"),
        "changes_count": out["changes_count"], "errors": out["errors"],
    }, ensure_ascii=False))
    return 0 if out["status"] == "ok" else 1

if __name__ == "__main__":
    sys.exit(main())
