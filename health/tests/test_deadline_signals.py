"""Offline, source-isolated checks: a secondary listing is NEVER official proof."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from deadline_signals import extract_deadline_leads

TITLE = "הליך הקצאה תחרותי להקצאת אישורי הקמה לעמדות ניתוח בינוניות במחוז צפון"


class DeadlineSignalTests(unittest.TestCase):
    def test_explicit_later_deadline_is_a_lead(self):
        html = f"<h1>{TITLE}</h1><p>מועד הגשה 16/01/2027</p>"
        data = extract_deadline_leads(html)
        self.assertTrue(data["title_matched"])
        self.assertIn("2027-01-16", [x["date"] for x in data["date_leads"]])

    def test_extension_history_retains_both_dates(self):
        html = f"<h1>{TITLE}</h1><p>מועד הגשה 16/12/2026</p><p>הארכת מועד מ-16/12/2026 ל-16/01/2027</p>"
        leads = extract_deadline_leads(html)["date_leads"]
        self.assertIn("2027-01-16", [x["date"] for x in leads])
        self.assertIn("2026-12-16", [x["date"] for x in leads])
        self.assertTrue(any(x["evidence"] == "extension_language" for x in leads))

    def test_public_reader_markdown_is_only_a_date_lead(self):
        markdown = f"Title: {TITLE}\\nURL Source: https://michraz360.co.il/michraz/42LGVSPi3O1\\nMarkdown Content:\\n# {TITLE}\\nמועד הגשה 16.01.2027"
        parsed = extract_deadline_leads(markdown)
        self.assertTrue(parsed["title_matched"])
        self.assertIn("2027-01-16", [x["date"] for x in parsed["date_leads"]])

    def test_unrelated_tender_cannot_trigger(self):
        html = "<h1>מכרז רכש ציוד למרפאה בתל אביב</h1><p>מועד הגשה 16/01/2027</p>"
        self.assertEqual(extract_deadline_leads(html)["date_leads"], [])

    def test_unlabelled_sidebar_date_is_ignored(self):
        html = f"<h1>{TITLE}</h1><p>מועד הגשה 16/12/2026</p><div>מכרזים נוספים 17/01/2027</div>"
        dates = [x["date"] for x in extract_deadline_leads(html)["date_leads"]]
        self.assertEqual(dates, ["2026-12-16"])

    def test_invalid_dates_and_script_injection_are_ignored(self):
        html = f"<h1>{TITLE}</h1><script>מועד הגשה 16/01/2027</script><p>מועד הגשה 32/13/2027</p>"
        self.assertEqual(extract_deadline_leads(html)["date_leads"], [])

    def test_explicit_date_does_not_imply_official_status(self):
        data = extract_deadline_leads(f"<h1>{TITLE}</h1><p>מועד הגשה 16.01.2027</p>")
        self.assertEqual(set(data), {"title_matched", "date_leads"})
        self.assertNotIn("official_deadline_verified", data)

    def test_unrelated_future_date_after_marketing_section_is_ignored(self):
        html = f"<h1>{TITLE}</h1><p>מועד הגשה 16/12/2026</p><h2>על משרד הבריאות</h2><p>הגשה עד 16/01/2027</p>"
        dates = [x["date"] for x in extract_deadline_leads(html)["date_leads"]]
        self.assertEqual(dates, ["2026-12-16"])


if __name__ == "__main__":
    unittest.main()
