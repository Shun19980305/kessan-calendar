"""Fill missing 決算短信 links in the static calendar."""
import argparse
import base64
import binascii
import calendar
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from http.client import HTTPException
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo


CALENDAR_YEAR = 2026  # RAW and DOCS_RAW use MMDD keys for Dec 2026-Jan 2027.
CALENDAR_END_YEAR = 2027
def calendar_year_for_month(month): return CALENDAR_END_YEAR if month == 1 else CALENDAR_YEAR
CODE = r"[0-9A-Z]{4}"
TEMPLATE = r"(?m)^const {}=`\n([^`]*?)^`;$"
QUARTER_OFFSETS = {"1Q": 9, "2Q": 6, "3Q": 3, "本": 0}
PDF_LIMIT = 24 * 1024 * 1024
INDEX_LIMIT = 4 * 1024 * 1024
IR_CMS = "azcms.ir-service.net"
TDNET = "api.arrowfront.jp"
TDNET_STORAGE = "mi-bucket-tdfile.s3.ap-northeast-1.amazonaws.com"
LOG = logging.getLogger("disclosures")


@dataclass(frozen=True)
class Source:
    month: int
    index: str
    pdf_origin: str
    jsonp: bool = False


SOURCES = {
    "4369": Source(1, "https://www.trichemical.com/ir/", "https://www.trichemical.com/ir/pdf/"),
    # Published data endpoint used by the issuer's financial_report.html page.
    "8057": Source(
        7, f"https://{IR_CMS}/_irvassetctgry.aspx?" + urlencode({
            "callback": "irvasset", "private": "1,2,3,4,16,17,18,19,20,21v6tXty80", "sort": 0,
        }), f"https://{IR_CMS}/DATA/8057/ir/", jsonp=True,
    ),
}


class SourceError(ValueError):
    """A discovery or validation step failed safely."""


@dataclass(frozen=True)
class Event:
    day: date
    code: str
    kind: str

    @property
    def key(self):
        return self.day.strftime("%m%d"), self.code


def normalize(text):
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))


def report_title(text):
    """Return fiscal year/month and calendar type for an original Japanese report."""
    match = re.fullmatch(
        r"(\d{4})年(1[0-2]|0?[1-9])月期"
        r"(第([123])四半期(?:\(中間期\))?|中間期)?決算短信"
        r"(?:[〔\[][^〔〕\[\]()]+[〕\]])?(?:\((?:連結|非連結|個別)\))?",
        normalize(text),
    )
    if match:
        year, month, label, number = match.groups()
        return int(year), int(month), f"{number}Q" if number else ("2Q" if label else "本")
    return None


def expected_period(event, month):
    """Find the most recent nominal quarter-end for the issuer's fiscal calendar."""
    offset = QUARTER_OFFSETS.get(event.kind)
    if offset is None:
        return None
    for year in range(event.day.year + 1, event.day.year - 2, -1):
        month_index = year * 12 + month - 1 - offset
        end_year, end_month = divmod(month_index, 12)
        end_month += 1
        end = date(end_year, end_month, calendar.monthrange(end_year, end_month)[1])
        # Calendar entries give the announcement date, but no fiscal year or closing day.
        if timedelta(0) <= event.day - end <= timedelta(days=100):
            return year, month, event.kind
    return None


def safe_url(url, hosts):
    if not isinstance(url, str) or not re.fullmatch(r"https://[A-Za-z0-9./_~?&=%+,-]+", url):
        raise SourceError("unsafe HTTPS URL")
    parts = urlsplit(url)
    if parts.netloc not in hosts or not parts.path or any(
        segment in (".", "..") for segment in parts.path.split("/")
    ):
        raise SourceError("URL outside source allowlist")
    return parts


def official_pdf_url(url, source):
    origin = urlsplit(source.pdf_origin)
    parts = safe_url(url, {origin.netloc})
    if parts.query or not parts.path.startswith(origin.path) or not re.fullmatch(
        r"/[A-Za-z0-9._/-]+\.pdf", parts.path
    ):
        raise SourceError("unexpected official PDF path")
    return url


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPENER = build_opener(NoRedirect())


def download(url, hosts, content_types, limit, *, body=None, headers=None, check_url=None):
    initial_url = url
    for attempt in range(3):
        url = initial_url
        deadline = time.monotonic() + 35
        try:
            for hop in range(4):
                safe_url(url, hosts)
                if check_url:
                    check_url(url)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError
                request = Request(url, data=body, headers={
                    "User-Agent": "kessan-calendar/1.0 (+https://github.com/Shun19980305/kessan-calendar)",
                    **(headers or {}),
                })
                try:
                    with OPENER.open(request, timeout=min(10, remaining)) as response:
                        if response.status != 200 or response.headers.get_content_type() not in content_types:
                            raise SourceError("unexpected HTTP status or Content-Type")
                        data = bytearray()
                        while len(data) <= limit and time.monotonic() < deadline:
                            block = response.read1(min(65536, limit + 1 - len(data)))
                            if not block:
                                return bytes(data)
                            data.extend(block)
                            if len(data) > limit:
                                raise SourceError("response exceeds size limit")
                        raise TimeoutError
                except HTTPError as error:
                    status, location = error.code, error.headers.get("Location")
                    error.close()
                    if status in (301, 302, 303, 307, 308) and body is None and location and hop < 3:
                        url = urljoin(url, location)
                        continue
                    if status not in (408, 429, 500, 502, 503, 504):
                        raise SourceError(f"HTTP {status}") from None
                    raise
        except (URLError, OSError, HTTPException):
            if attempt == 2:
                raise SourceError("HTTP request failed after three attempts") from None
            LOG.warning("%s request failed, retry %d/2", urlsplit(initial_url).hostname, attempt + 1)
            time.sleep(2 ** attempt)
    raise AssertionError("retry loop exited")


def jsonp_rows(payload):
    # Decode only the known callback envelope and JSON arrays of strings.
    # The issuer sends unquoted keys, so the complete response is not JSON.
    envelope = re.fullmatch(r"irvasset\(\{(.*)\}\);?", payload.decode("utf-8-sig").strip(), re.S)
    if not envelope:
        raise SourceError("invalid issuer data wrapper")
    fields = {}
    remaining = envelope[1]
    decoder = json.JSONDecoder()
    while remaining:
        key = re.match(r"\s*(date|title|url|size|category|type)\s*:\s*", remaining)
        if not key or key[1] in fields:
            raise SourceError("invalid issuer data key")
        values, end = decoder.raw_decode(remaining, key.end())
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            raise SourceError("invalid issuer data column")
        fields[key[1]] = values
        remaining = remaining[end:].strip()
        if remaining:
            if not remaining.startswith(",") or not remaining[1:].strip():
                raise SourceError("invalid issuer data separator")
            remaining = remaining[1:]
    return zip(fields["title"], fields["url"], fields["date"], strict=True)


class ReportLinks(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.href = None
        self.label = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.href = dict(attrs).get("href")
            self.label = []

    def handle_data(self, data):
        if self.href:
            self.label.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.href:
            self.links.append(("".join(self.label), self.href, None))
            self.href = None


def issuer_reports(source):
    hosts = {urlsplit(source.index).netloc}
    if source.jsonp:
        data = download(source.index, hosts, {"application/x-javascript"}, INDEX_LIMIT)
        reports = jsonp_rows(data)
    else:
        data = download(source.index, hosts, {"text/html"}, INDEX_LIMIT)
        parser = ReportLinks()
        parser.feed(data.decode("utf-8-sig"))
        parser.close()
        reports = parser.links

    candidates = set()
    for title, url, published in reports:
        period = report_title(title)
        if not period:
            continue
        if published is not None:
            match = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})(?: \d{1,2}:\d{2}:\d{2} [AP]M)?", published)
            if not match:
                continue
            month, day, year = map(int, match.groups())
            published = date(year, month, day)
        try:
            url = official_pdf_url(urljoin(source.index, url), source)
        except SourceError:
            continue
        candidates.add((period, url, published))
    return candidates


def cover_text(pdf):
    if not re.match(rb"%PDF-\d\.\d(?:\r|\n)", pdf):
        raise SourceError("invalid PDF signature")
    try:
        result = subprocess.run(
            ["pdftotext", "-f", "1", "-l", "1", "-layout", "-enc", "UTF-8", "-", "-"],
            input=pdf, capture_output=True, check=True, timeout=12,
            env={"PATH": os.defpath, "LANG": "C.UTF-8"},
        )
    except (OSError, subprocess.SubprocessError):
        raise SourceError("could not read PDF cover") from None
    return result.stdout.decode("utf-8")


def verify_pdf(pdf, event, period):
    lines = [normalize(line) for line in cover_text(pdf).splitlines() if line.strip()]
    # Only accept the headline and metadata on the cover, not comparison dates
    # and periods inside the financial tables.
    if not lines or not any(report_title(line) == period for line in lines[:3]):
        raise SourceError("PDF title, fiscal period or document type does not match")
    metadata = lines[:10]
    code_regex = rf"(?:証券コード|コード番号|銘柄コード|コード)[:：]?{event.code}(?=URL|$|[^0-9A-Z])"
    if not any(re.search(code_regex, line) for line in metadata):
        raise SourceError("PDF company code does not match")
    if not any(re.fullmatch(r"(\d{4})年0?(\d{1,2})月0?(\d{1,2})日", line)
               and tuple(map(int, re.findall(r"\d+", line))) == (
                   event.day.year, event.day.month, event.day.day
               ) for line in metadata):
        raise SourceError("PDF publication date does not match")


def tdnet_request(endpoint, key, params):
    response = json.loads(download(
        f"https://{TDNET}/{endpoint}", {TDNET}, {"application/json"}, 2 * PDF_LIMIT,
        body=json.dumps({"accessKey": key, **params}).encode(),
        headers={"x-api-key": key, "Content-Type": "application/json"},
    ))
    if not isinstance(response, dict) or response.get("statusCode") != "200":
        raise SourceError("TDnet API returned an error")
    return response


def verify_tdnet(event, period, key):
    day = event.day.isoformat()
    entries = tdnet_request("tdlist", key, {
        "code": event.code, "dateFrom": day, "dateTo": day, "editDelFlag": None,
    })["publiclyList"]
    ids = {
        item["disclosureNumber"] for item in entries
        if item["code"] == event.code + "0" and item["disclosedDate"] == day
        and item.get("handlingType") != "delete" and item.get("pdfGeneralFlag") in {"1", "2"}
        and report_title(item["title"]) == period
        and re.fullmatch(r"\d{14}", item["disclosureNumber"])
    }
    if len(ids) != 1:
        raise SourceError("TDnet has no unique full-text match")
    document = tdnet_request("tdfile", key, {
        "disclosureNumber": ids.pop(), "fileTypeFlag": "g",
    })
    if document.get("responseType") == "1":
        encoded = document["fileData"]
    elif document.get("responseType") == "2":
        encoded = download(
            document["fileUrl"], {TDNET_STORAGE}, {"text/plain", "application/octet-stream"},
            2 * PDF_LIMIT,
        ).strip()
    else:
        raise SourceError("unexpected TDnet document response")
    try:
        pdf = base64.b64decode(encoded, validate=True)
    except binascii.Error:
        raise SourceError("invalid TDnet file encoding") from None
    if len(pdf) > PDF_LIMIT:
        raise SourceError("TDnet PDF exceeds size limit")
    verify_pdf(pdf, event, period)


def template(html, name):
    matches = list(re.finditer(TEMPLATE.format(name), html))
    if len(matches) != 1:
        raise ValueError(f"expected exactly one {name} block")
    return matches[0]


def read_calendar(html):
    events = {}
    for row in template(html, "RAW")[1].splitlines():
        day, code, _, kind, *_ = row.split("|")
        if not re.fullmatch(CODE, code) or not re.fullmatch(r"\d{4}", day):
            raise ValueError("invalid calendar key")
        event = Event(date(calendar_year_for_month(int(day[:2])), int(day[:2]), int(day[2:])), code, kind)
        if event.key in events:
            raise ValueError("duplicate calendar key")
        events[event.key] = event

    docs = {}
    for row in template(html, "DOCS_RAW")[1].splitlines():
        day, code, earnings, slides = row.split("|")
        key = day, code
        if key in docs:
            raise ValueError("duplicate DOCS_RAW key")
        docs[key] = earnings, slides
    return events, docs


def apply_updates(html, updates):
    events, existing = read_calendar(html)
    for key, url in updates.items():
        if key not in events or existing.get(key, ("", ""))[0] or key[1] not in SOURCES:
            raise ValueError("new links must fill missing calendar entries")
        official_pdf_url(url, SOURCES[key[1]])

    block = template(html, "DOCS_RAW")
    rows = []
    for row in block[1].splitlines():
        day, code, earnings, slides = row.split("|")
        rows.append("|".join((day, code, updates.get((day, code), earnings), slides)))
    rows.extend("|".join((*key, updates[key], "")) for key in sorted(updates.keys() - existing.keys()))
    start, end = block.span(1)
    updated = html[:start] + "".join(row + "\n" for row in rows) + html[end:]
    actual_events, actual_docs = read_calendar(updated)
    expected_docs = {**existing, **{key: (url, existing.get(key, ("", ""))[1])
                                    for key, url in updates.items()}}
    new_start, new_end = template(updated, "DOCS_RAW").span(1)
    if (actual_events != events or actual_docs != expected_docs
            or html[:start] != updated[:new_start] or html[end:] != updated[new_end:]):
        raise ValueError("unexpected index.html diff")
    return updated


def pending_events(events, docs, today, day=None, code=None):
    recent = today - timedelta(days=3 if today.weekday() == 0 else 1)
    eligible = [
        event for event in events.values()
        if event.day < today and (day is None or event.day == day)
        and (code is None or event.code == code) and not docs.get(event.key, ("", ""))[0]
    ]
    # Unfilled entries are their own retry queue, including older missed runs.
    return sorted(eligible, key=lambda event: (event.day < recent, -event.day.toordinal(), event.code))


def discover(events, tdnet_key, *, source_errors=None):
    if source_errors is None:
        source_errors = []
    indexes = {}
    updates = {}
    unsupported = set()
    for event in events:
        source = SOURCES.get(event.code)
        if source is None:
            unsupported.add(event.code)
            continue
        log_key = f"{event.day.isoformat()} {event.code}"
        period = expected_period(event, source.month)
        if period is None:
            LOG.warning("%s has no supported fiscal period", log_key)
            continue
        if event.code not in indexes:
            try:
                indexes[event.code] = issuer_reports(source)
            except (ValueError, KeyError, TypeError):
                # Do not log untrusted response values or signed URLs.
                source_errors.append("issuer_index")
                LOG.warning("%s issuer index could not be read", log_key)
                indexes[event.code] = set()
        verified = set()
        urls = sorted({url for title, url, published in indexes[event.code]
                       if title == period and published in (None, event.day)})
        for url in urls:
            try:
                pdf = download(url, {urlsplit(url).netloc}, {"application/pdf"}, PDF_LIMIT,
                               check_url=lambda candidate: official_pdf_url(candidate, source))
                verify_pdf(pdf, event, period)
                verified.add(url)
            except (ValueError, KeyError, TypeError) as error:
                detail = str(error) if isinstance(error, SourceError) else type(error).__name__
                source_errors.append("issuer_pdf")
                LOG.warning("%s rejected issuer PDF (%s)", log_key, detail)
        if len(verified) != 1:
            LOG.warning("%s has %d verified issuer PDFs, leaving entry pending", log_key, len(verified))
            continue
        if tdnet_key:
            try:
                verify_tdnet(event, period, tdnet_key)
            except (ValueError, KeyError, TypeError) as error:
                detail = str(error) if isinstance(error, SourceError) else type(error).__name__
                source_errors.append("tdnet")
                LOG.warning("%s TDnet validation failed (%s), leaving entry pending", log_key, detail)
                continue
        updates[event.key] = verified.pop()
        LOG.info("%s verified through %s", log_key, "issuer IR and TDnet" if tdnet_key else "issuer IR")
    if unsupported:
        LOG.warning("%d pending issuer codes have no configured official IR source", len(unsupported))
    return updates


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--index", type=Path, default=Path("index.html"))
    parser.add_argument("--date", type=date.fromisoformat, help="only check this JST announcement date")
    parser.add_argument("--code", help="only check this calendar code")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--require-match", action="store_true", help="fail unless a new link is verified")
    parser.add_argument("--source-errors", type=Path, help="write the number of source validation failures")
    args = parser.parse_args()
    if args.code and not re.fullmatch(CODE, args.code):
        parser.error("--code must be a four-character issuer code")

    html = args.index.read_bytes().decode("utf-8")
    events, docs = read_calendar(html)
    today = datetime.now(ZoneInfo("Asia/Tokyo")).date()
    pending = pending_events(events, docs, today, args.date, args.code)
    tdnet_key = os.environ.get("TDNET_API_KEY")
    LOG.info("%d pending calendar rows through %s JST, TDnet %s",
             len(pending), today - timedelta(days=1), "enabled" if tdnet_key else "unconfigured")
    source_errors = []
    updates = discover(pending, tdnet_key, source_errors=source_errors)
    if args.source_errors:
        args.source_errors.write_text(str(len(source_errors)) + "\n", encoding="ascii")
    if not updates:
        LOG.info("No verified additions")
        return int(args.require_match)

    updated = apply_updates(html, updates)
    if not args.dry_run:
        with tempfile.NamedTemporaryFile(dir=args.index.parent, delete=False) as handle:
            temporary = Path(handle.name)
        try:
            temporary.write_bytes(updated.encode("utf-8"))
            temporary.chmod(args.index.stat().st_mode & 0o777)
            temporary.replace(args.index)
        finally:
            temporary.unlink(missing_ok=True)
    LOG.info("%d verified additions%s", len(updates), " (dry run)" if args.dry_run else "")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
