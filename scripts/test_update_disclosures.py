from datetime import date
from email.message import Message
from io import BytesIO
from pathlib import Path
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError

import update_disclosures as updater


EVENT = updater.Event(date(2026, 12, 3), "8057", "1Q")
PERIOD = (2027, 7, "1Q")
TITLE = "2027年７月期 第１四半期決算短信〔日本基準〕（連結）"
URL = "https://azcms.ir-service.net/DATA/8057/ir/verified.pdf"
FIXTURE = """<script>
const RAW=`
1203|8057|内田洋行|1Q|15:00|1315|11.88|12.32|5.8
1204|9678|カナモト|本|15:00|2031|
1206|4369|トリケミカル研究所|3Q|15:00|893|
`;
const DOCS_RAW=`
1203|8057||20261203/140120261203591160
1204|9678|20261204/20261204591161|
`;
</script>
"""


class CalendarTests(unittest.TestCase):
    def test_live_calendar_schema(self):
        html = (Path(__file__).resolve().parents[1] / "index.html").read_text()
        events, docs = updater.read_calendar(html)
        self.assertEqual(events[EVENT.key], EVENT)
        self.assertIn(("1113", "7182"), docs)

    def test_only_missing_earnings_column_changes(self):
        result = updater.apply_updates(FIXTURE, {EVENT.key: URL})
        self.assertEqual(result, FIXTURE.replace("1203|8057||", f"1203|8057|{URL}|"))
        self.assertEqual(updater.apply_updates(result, {}), result)
        with self.assertRaises(ValueError):
            updater.apply_updates(result, {EVENT.key: URL})
        with self.assertRaises(ValueError):
            updater.apply_updates(FIXTURE, {("1202", "8057"): URL})

    def test_new_row_is_appended_and_legacy_links_stay_intact(self):
        without_row = FIXTURE.replace("1203|8057||20261203/140120261203591160\n", "")
        result = updater.apply_updates(without_row, {EVENT.key: URL})
        self.assertIn("1204|9678|20261204/20261204591161|\n", result)
        self.assertEqual(updater.read_calendar(result)[1][EVENT.key], (URL, ""))

    def test_monday_weekend_and_old_missing_entries(self):
        events = {}
        for day in (1, 4, 5, 6, 7, 8):
            event = updater.Event(date(2026, 12, day), "8057", "1Q")
            events[event.key] = event
        docs = {("1205", "8057"): ("existing", "")}
        found = updater.pending_events(events, docs, date(2026, 12, 7))
        self.assertEqual([event.day.day for event in found], [6, 4, 1])


class SourceTests(unittest.TestCase):
    def test_jsonp_is_only_literal_data(self):
        body = b'irvasset({date:["12/3/2026"],title:["hello"],url:["https://a.test/x.pdf"]});'
        self.assertEqual(list(updater.jsonp_rows(body)), [("hello", "https://a.test/x.pdf", "12/3/2026")])
        for payload in (body + b"alert(1)", body.replace(b'["hello"]', b'[alert(1)]'),
                        body.replace(b'["12/3/2026"]', b'[]')):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                list(updater.jsonp_rows(payload))

    def test_pdf_url_rejects_other_hosts_and_html_delimiters(self):
        source = updater.SOURCES[EVENT.code]
        for url in (
            "http://azcms.ir-service.net/DATA/8057/ir/a.pdf",
            "https://azcms.ir-service.net.evil.test/DATA/8057/ir/a.pdf",
            "https://azcms.ir-service.net/DATA/1234/ir/a.pdf",
            URL + "?expires=60",
            URL + '|x`</script>',
            URL.replace("verified", "../other/verified"),
            URL.replace("verified", "%2e%2e/verified"),
        ):
            with self.subTest(url=url), self.assertRaises(updater.SourceError):
                updater.official_pdf_url(url, source)

    def test_http_redirect_is_revalidated_and_auth_is_not_forwarded(self):
        headers = Message()
        headers["Location"] = "https://offsite.test/payload"
        for body in (None, b"{}"):
            error = HTTPError(URL, 302, "Redirect", headers, None)
            with patch.object(updater.OPENER, "open", side_effect=error) as request:
                with self.assertRaises(updater.SourceError):
                    updater.download(URL, {updater.IR_CMS}, {"application/pdf"}, 100, body=body)
                self.assertEqual(request.call_count, 1)

    def test_request_retries_and_checks_status_and_content_type(self):
        class Response(BytesIO):
            status = 200
            headers = Message()

        Response.headers["Content-Type"] = "application/pdf"
        with patch.object(updater.OPENER, "open", side_effect=[URLError("offline"), Response(b"test")]), \
                patch.object(updater.time, "sleep"):
            self.assertEqual(updater.download(URL, {updater.IR_CMS}, {"application/pdf"}, 4), b"test")

        for status, content_type, payload in ((206, "application/pdf", b"test"),
                                               (200, "text/html", b"test"),
                                               (200, "application/pdf", b"larger")):
            response = Response(payload)
            response.status = status
            response.headers.replace_header("Content-Type", content_type)
            with patch.object(updater.OPENER, "open", return_value=response):
                with self.assertRaises(updater.SourceError):
                    updater.download(URL, {updater.IR_CMS}, {"application/pdf"}, 4)

    def test_period_and_document_type(self):
        self.assertEqual(updater.expected_period(EVENT, 7), PERIOD)
        self.assertEqual(updater.report_title(TITLE), PERIOD)
        self.assertEqual(updater.report_title("2027年7月期 第2四半期（中間期）決算短信"), (2027, 7, "2Q"))
        self.assertIsNone(updater.report_title("（訂正）" + TITLE))
        self.assertIsNone(updater.report_title(TITLE + "の補足説明資料"))

    def test_cover_rejects_wrong_code_date_period_and_type(self):
        text = f"{TITLE}\n2026年12月3日\nコード番号 8057 URL https://www.uchida.co.jp/\n"
        with patch.object(updater, "cover_text", return_value=text):
            updater.verify_pdf(b"", EVENT, PERIOD)
        for before, after in (("8057", "80570"), ("8057", "8067"), ("12月3日", "12月2日"),
                              ("2027年", "2026年"), ("第１", "第２"), ("決算短信", "決算説明資料")):
            with patch.object(updater, "cover_text", return_value=text.replace(before, after)):
                with self.assertRaises(updater.SourceError):
                    updater.verify_pdf(b"", EVENT, PERIOD)
        with self.assertRaisesRegex(updater.SourceError, "signature"):
            updater.cover_text(b"<!doctype html>")

    def test_optional_tdnet_matches_code_date_type_and_full_pdf(self):
        row = {"code": "80570", "disclosedDate": "2026-12-03", "title": TITLE,
               "pdfGeneralFlag": "1", "disclosureNumber": "20261203591159"}
        index = {"publiclyList": [dict(row, code="80670"), dict(row, handlingType="delete"), row]}
        document = {"responseType": "1", "fileData": "JVBERi0xLjQK"}
        with patch.object(updater, "tdnet_request", side_effect=[index, document]) as request, \
                patch.object(updater, "verify_pdf") as verify:
            updater.verify_tdnet(EVENT, PERIOD, "dummy-key")
            self.assertEqual(request.call_args.args[-1], {"disclosureNumber": "20261203591159", "fileTypeFlag": "g"})
            verify.assert_called_once_with(b"%PDF-1.4\n", EVENT, PERIOD)

    def test_duplicates_are_checked_once_and_failures_leave_pending(self):
        candidates = [(PERIOD, URL, EVENT.day), (PERIOD, URL, None)]
        with patch.object(updater, "issuer_reports", return_value=candidates), \
                patch.object(updater, "download", return_value=b"invalid") as download:
            self.assertEqual(updater.discover([EVENT], None), {})
            self.assertEqual(download.call_count, 1)


if __name__ == "__main__":
    unittest.main()
