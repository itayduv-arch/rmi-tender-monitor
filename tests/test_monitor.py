import unittest
from monitor import tender_id, normalize_tender, compare, discover

class MonitorTests(unittest.TestCase):
    def make(self):
        return {"MichrazID": 20250470, "MichrazName": "470/2025",
                "MessageDetails": {"messageText":"המכרז טרם נפתח להגשת הצעות"},
                "ReadyForHagasha": None, "HagashaMekuvenet": True,
                "MichrazDocList":[{"RowID":135312,"DocName":"הודעת דחייה.pdf","UpdateDate":"2026-10-12T00:00:00+03:00"}]}

    def test_number_to_internal_id(self):
        self.assertEqual(tender_id("470/2025"), 20250470)
        self.assertEqual(tender_id("149/2025"), 20250149)

    def test_not_open_from_rmi_message(self):
        obj = normalize_tender(self.make(),"470/2025","הוד השרון")
        self.assertEqual(obj["submission_state"],"not_open_according_to_official_message")
        self.assertEqual(obj["document_count"],1)

    def test_api_success_not_equivalent_to_open(self):
        obj=self.make()
        obj["MessageDetails"]={"messageText":"אין הודעה"}
        self.assertEqual(normalize_tender(obj,"470/2025","הוד השרון")["submission_state"],"unverified")

    def test_new_docs_are_reported(self):
        before = normalize_tender(self.make(),"470/2025","הוד השרון")
        after_data=self.make()
        after_data["MichrazDocList"].append({"RowID":135400,"DocName":"חוברת המכרז.pdf","UpdateDate":"2026-11-16T00:00:00+02:00"})
        after=normalize_tender(after_data,"470/2025","הוד השרון")
        result=compare(before,after,"470/2025")
        self.assertTrue(any(x["field"]=="documents" and x["added"][0]["RowID"]==135400 for x in result))

    def test_first_baseline_is_not_an_alert(self):
        t=normalize_tender(self.make(),"470/2025","הוד השרון")
        self.assertEqual(compare(None,t,"470/2025"),[])

    def test_pdf_content_change_is_not_silently_ignored(self):
        before=normalize_tender(self.make(),"470/2025","הוד השרון")
        after=normalize_tender(self.make(),"470/2025","הוד השרון")
        before["pdf_checks"]={"135312":{"sha256":"old"}}
        after["pdf_checks"]={"135312":{"sha256":"new"}}
        result=compare(before,after,"470/2025")
        self.assertTrue(any(x["field"]=="pdf_document_content_sha256" for x in result))

    def test_pdf_network_gap_does_not_claim_content_change(self):
        before=normalize_tender(self.make(),"470/2025","הוד השרון")
        after=normalize_tender(self.make(),"470/2025","הוד השרון")
        before["pdf_checks"]={"135312":{"sha256":"known"}}
        after["pdf_checks"]={}
        self.assertFalse(any(x["field"]=="pdf_document_content_sha256" for x in compare(before,after,"470/2025")))

    def test_wrong_tender_refused(self):
        data=self.make()
        with self.assertRaises(ValueError):
            normalize_tender(data,"182/2025","גנות")

    def test_expanded_village_discovery(self):
        sample=[
            {"MichrazID": 20260004, "MichrazName": "4/2026", "KodYeshuv": 230, "KodYeudMichraz": 1},
            {"MichrazID": 20260005, "MichrazName": "5/2026", "KodYeshuv": 722, "KodYeudMichraz": 1},
            {"MichrazID": 20260006, "MichrazName": "6/2026", "KodYeshuv": 9999, "Shchuna": "צומת סביון", "KodYeudMichraz": 2},
        ]
        candidates = discover(sample, None)["candidate_count"]
        self.assertEqual(candidates["כפר מעש"], 1)
        self.assertEqual(candidates["מגשימים"], 1)
        self.assertEqual(candidates["סביון"], 0)

    def test_ganei_azar_is_listed_under_ramat_gan_code(self):
        rows=[{"MichrazID":20240007,"MichrazName":"7/2024",
               "KodYeshuv":8600,"KodYeudMichraz":2,"Shchuna":"גני אז\"ר",
               "PirsumDate":"2024-01-10T00:00:00+02:00"}]
        data=discover(rows,None)
        self.assertEqual(data["candidate_count"]["כפר אז״ר"],1)
        self.assertEqual(data["municipality_review"]["code"],8600)
        self.assertEqual(data["municipality_review"]["total_municipality_residential"],1)

    def test_alias_can_be_mixed_use_and_still_needs_review(self):
        rows=[{"MichrazID":20230049,"MichrazName":"49/2023",
               "KodYeshuv":8600,"KodYeudMichraz":20,"Shchuna":"גני אזר",
               "PirsumDate":"2023-03-02T00:00:00+02:00"}]
        data=discover(rows,None)
        self.assertEqual(data["candidate_count"]["כפר אז״ר"],1)
        self.assertEqual(data["municipality_review"]["total_municipality_residential"],0)

    def test_location_discovery_reports_incomplete_coverage(self):
        rows=[{"MichrazID":20260123,"MichrazName":"123/2026","KodYeshuv":587,"KodYeudMichraz":1},
              {"MichrazID":20260456,"MichrazName":"456/2026","KodYeudMichraz":1,"Shchuna":"כפר אז״ר"}]
        x=discover(rows,None)
        self.assertEqual(x["candidate_count"]["סביון"],1)
        self.assertEqual(x["candidate_count"]["כפר אז״ר"],1)
        self.assertIn("does not prove",x["coverage_warning"])

    def test_new_central_locations_official_code_and_name_clues(self):
        rows=[
            {"MichrazID":20260188,"MichrazName":"188/2026",
             "KodYeshuv":182,"KodYeudMichraz":1,"Shchuna":"הנוטר"},
            {"MichrazID":20250153,"MichrazName":"153/2025",
             "KodYeshuv":202,"KodYeudMichraz":1,"Shchuna":"בית עובד"},
            {"MichrazID":20250155,"MichrazName":"155/2025",
             "KodYeshuv":670,"KodYeudMichraz":1,"Shchuna":"משמר אילון"},
            {"MichrazID":20260112,"MichrazName":"112/2026",
             "KodYeshuv":673,"KodYeudMichraz":1},
            {"MichrazID":20260081,"MichrazName":"81/2026",
             "KodYeshuv":12345,"KodYeudMichraz":1,"Shchuna":"בית נחמיה"},
            {"MichrazID":20260082,"MichrazName":"82/2026",
             "KodYeshuv":12346,"KodYeudMichraz":1,"Shchuna":"כפר דניאל"},
            {"MichrazID":20260083,"MichrazName":"83/2026",
             "KodYeshuv":12347,"KodYeudMichraz":1,"Shchuna":"גינתון"},
            {"MichrazID":20260084,"MichrazName":"84/2026",
             "KodYeshuv":12348,"KodYeudMichraz":1,"Shchuna":"בית חנן"},
        ]
        d=discover(rows,None)
        for name in ("אבן יהודה","בית עובד","משמר איילון","כפר טרומן",
                     "בית נחמיה","כפר דניאל","גינתון","בית חנן"):
            self.assertEqual(d["candidate_count"][name],1,name)
        self.assertIn("CBS locality codes", d["coverage_warning"])

    def test_new_villages_match_cbs_codes_without_neighborhood_name(self):
        samples=[
            {"MichrazID":20260801,"MichrazName":"801/2026","KodYeshuv":784,"KodYeudMichraz":1},
            {"MichrazID":20260802,"MichrazName":"802/2026","KodYeshuv":863,"KodYeudMichraz":1},
            {"MichrazID":20260803,"MichrazName":"803/2026","KodYeshuv":159,"KodYeudMichraz":1},
            {"MichrazID":20260804,"MichrazName":"804/2026","KodYeshuv":707,"KodYeudMichraz":1},
        ]
        c=discover(samples,None)["candidate_count"]
        for name in ("בית נחמיה","גינתון","בית חנן","כפר דניאל"):
            self.assertEqual(c[name],1,name)

    def test_named_matches_never_confuse_irrelevant_purpose(self):
        rows=[{"MichrazID":20260083,"MichrazName":"83/2026",
               "KodYeshuv":12347,"KodYeudMichraz":9,"Shchuna":"גינתון"}]
        self.assertEqual(discover(rows,None)["candidate_count"]["גינתון"],0)

    def test_ganei_yehuda_alias_and_savyon_pool(self):
        rows = [
            {"MichrazID":20260901,"KodYeshuv":587,"KodYeudMichraz":1,"Shchuna":"גני-יהודה"},
            {"MichrazID":20260902,"KodYeshuv":587,"KodYeudMichraz":1,"Shchuna":""},
            {"MichrazID":20260903,"KodYeshuv":9999,"KodYeudMichraz":1,"Shchuna":"גני יהודה"},
            {"MichrazID":20260904,"KodYeshuv":9999,"KodYeudMichraz":1,"Shchuna":"גני תקווה"},
            {"MichrazID":20260905,"KodYeshuv":587,"KodYeudMichraz":9,"Shchuna":"גני יהודה"},
        ]
        d = discover(rows, None)
        self.assertEqual(d["candidate_count"]["גני יהודה"], 2)
        self.assertEqual(d["candidate_count"]["סביון"], 2)

    def test_nof_yam_and_herzliya_review_are_separate(self):
        rows = [
            {"MichrazID":20260911,"KodYeshuv":6400,"KodYeudMichraz":1,"Shchuna":"נוף-ים"},
            {"MichrazID":20260912,"KodYeshuv":6400,"KodYeudMichraz":2,"Shchuna":""},
            {"MichrazID":20260913,"KodYeshuv":6400,"KodYeudMichraz":1,"Shchuna":"אפולוניה"},
            {"MichrazID":20260914,"KodYeshuv":6400,"KodYeudMichraz":9,"Shchuna":"נוף ים"},
            {"MichrazID":20260915,"KodYeshuv":9999,"KodYeudMichraz":1,"Shchuna":"ארסוף"},
        ]
        d = discover(rows, None)
        self.assertEqual(d["candidate_count"]["נוף ים"], 1)
        self.assertEqual(d["candidate_count"]["אפולוניה"], 1)
        self.assertEqual(d["candidate_count"]["ארסוף"], 1)
        self.assertEqual(d["herzliya_municipality_review"]["total_municipality_residential"], 3)
        self.assertNotIn(20260912, [x["MichrazID"] for x in d["candidates"]["נוף ים"]])
        self.assertEqual(d["candidate_count"]["סביון"], 0)

if __name__ == "__main__":
    unittest.main()
