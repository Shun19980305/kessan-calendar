import json
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest.mock import patch

import build_earnings_json as feed
import update_disclosures as existing

STAMP=datetime(2026,12,9,tzinfo=timezone.utc)


class PublicFeedTests(unittest.TestCase):
    def setUp(self):
        self.html=(feed.ROOT/"index.html").read_text()
        self.reviewed=json.loads(feed.REVIEWED.read_text())

    def build(self,html=None,**kw):
        return feed.build(html or self.html,"a"*40,STAMP,self.reviewed,**kw)

    def test_verified_and_absent_records_without_metrics(self):
        doc=self.build()
        verified=[row for row in doc["documents"] if row["document_status"]=="verified"]
        self.assertEqual({v["code"] for v in verified},{"2593","4369","8057","9678"})
        self.assertTrue(any(v["document_status"]=="not_listed" for v in doc["documents"]))
        self.assertTrue(any(v["document_status"]=="unverified_link" for v in doc["documents"]))
        forbidden={"cap","per","roe","roa","holdings","confidence","api_key"}
        self.assertTrue(all(not forbidden.intersection(row) for row in doc["documents"]))
        self.assertGreater(doc["stale_after"],doc["generated_at"])
        matched=next(r for r in verified if r["code"]=="4369")
        self.assertEqual(matched["publication_date"],"2026-11-30")
        self.assertEqual(matched["calendar_period"],"3Q")

    def test_bad_source_and_duplicates_never_replace_previous_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"index.json"
            feed.publish(path,self.build())
            prev=path.read_bytes()
            changed=self.html.replace("20261130.pdf","unavailable.pdf")
            with self.assertRaisesRegex(ValueError,"retrieval failed"):
                feed.publish(path,self.build(changed,verify=lambda *_: (_ for _ in ()).throw(OSError("test"))))
            self.assertEqual(path.read_bytes(),prev)
            with self.assertRaisesRegex(ValueError,"duplicate calendar key"):
                self.build(self.html.replace("1130|4369|トリケミカル研究所","1203|8057|内田洋行"))
            self.assertEqual(path.read_bytes(),prev)

    def test_correction_requires_matched_date_code_and_period(self):
        event=existing.Event(date(2026,11,30),"4369","3Q")
        period=(2027,1,"3Q")
        cover="（訂正）2027年1月期 第3四半期決算短信〔日本基準〕（連結）\n2026年11月30日\n上場会社名 株式会社トリケミカル研究所\nコード番号 4369"
        with patch.object(existing,"cover_text",return_value=cover):
            self.assertEqual(feed.checked_cover(b"",event,"トリケミカル研究所",period),"correction")
        with patch.object(existing,"cover_text",return_value=cover.replace("4369","1111")):
            with self.assertRaises(ValueError):
                feed.checked_cover(b"",event,"トリケミカル研究所",period)


if __name__=="__main__":
    unittest.main()
