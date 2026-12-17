"""Conservatively extract *unverified* deadline leads from one secondary tender page.

Only labelled deadlines or explicit extension statements count; unrelated dates
and scripts are ignored. The result must never be treated as an official deadline.
"""
from __future__ import annotations

import re
from datetime import datetime
from html.parser import HTMLParser

DATE = r"(?<!\\d)\\d{1,2}[./]\\d{1,2}[./]20\\d{2}(?!\\d)"
LABEL = re.compile(
    r"(?:מועד\\s+(?:אחרון\\s+ל)?הגשה|מועד\\s+ההגשה|מועד\\s+הגשת\\s+הצעות|הגשה\\s+עד)"
    + r"[^.!?]{0,90}?(" + DATE + r")",
)
EXTENSION = re.compile(
    r"(?:הארכ(?:ת|ה)|נדח(?:ה|ית)|שינוי\\s+מועד)"
    + r"[^.!?]{0,150}",
)
DATE_RE = re.compile(DATE)


class _VisibleText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript", "template"}:
            self.skip += 1

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript", "template"} and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def _date(raw):
    try:
        return datetime.strptime(raw.replace(".", "/"), "%d/%m/%Y").date().isoformat()
    except ValueError:
        return None


def extract_deadline_leads(document: str) -> dict:
    """Extract *potential* deadline dates only from the relevant tender's text.

    Does not infer official acceptance, closure, or extension from third parties.
    """
    parser = _VisibleText()
    parser.feed(document[:2_000_000])
    visible = re.sub(r"\\s+", " ", " ".join(parser.parts))
    anchors = ("הליך הקצאה תחרותי", "הליך תחרותי להקצאת")
    offsets = [visible.find(a) for a in anchors if a in visible]
    if not offsets:
        return {"title_matched": False, "date_leads": []}
    position = min(offsets)
    heading = visible[position:position + 350]
    if not ("צפון" in heading and ("בינוני" in heading or "בינוניות" in heading)
            and ("כירורג" in heading or "ניתוח" in heading)):
        return {"title_matched": False, "date_leads": []}
    section = visible[position:position + 5500].split("על משרד הבריאות", 1)[0]
    leads = []
    for match in LABEL.finditer(section):
        date = _date(match.group(1))
        if date:
            leads.append({"date": date, "evidence": "deadline_label",
                          "excerpt": section[max(0, match.start() - 35):match.end() + 45][:190]})
    for match in EXTENSION.finditer(section):
        nearby_dates = [(m.group(0), _date(m.group(0))) for m in DATE_RE.finditer(match.group(0))]
        for raw, date in nearby_dates:
            if date:
                leads.append({"date": date, "evidence": "extension_language",
                              "excerpt": match.group(0)[:190]})
    unique = {}
    for lead in leads:
        unique[(lead["date"], lead["evidence"])] = lead
    return {"title_matched": True, "date_leads": list(unique.values())[:12]}
