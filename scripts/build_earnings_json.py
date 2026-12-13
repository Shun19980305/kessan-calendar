"""Build a public calendar feed using only explicitly allowed metadata."""
import argparse
import json
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from jsonschema import Draft202012Validator, FormatChecker

import update_disclosures as existing

ROOT=Path(__file__).resolve().parents[1]
SCHEMA=ROOT/"earnings/v1/schema.json"
REVIEWED=ROOT/"scripts/verified_public_documents.json"
IR={
    "4369":"https://www.trichemical.com/ir/",
    "8057":"https://www.uchida.co.jp/company/ir/library/financial_report.html",
    "2593":"https://www.itoen.co.jp/ir/",
    "9678":"https://www.kanamoto.co.jp/ir/",
}


def checked_cover(pdf,event,name,period):
    lines=[existing.normalize(line) for line in existing.cover_text(pdf).splitlines() if line.strip()]
    correction=False
    for line in lines[:3]:
        corrected=re.fullmatch(r"\((?:訂正|訂正・数値データ訂正)\)(.+)",line)
        if corrected and existing.report_title(corrected[1])==period:
            code=rf"(?:証券コード|コード番号|銘柄コード|コード)[:：]?{event.code}(?=URL|$|[^0-9A-Z])"
            day=f"{event.day.year}年0?{event.day.month}月0?{event.day.day}日"
            if not any(re.search(code,x) for x in lines[:10]) or not any(re.fullmatch(day,x) for x in lines[:10]):
                raise ValueError("訂正版PDFの銘柄または公表日不一致")
            correction=True
            break
    if not correction:
        existing.verify_pdf(pdf,event,period)
    expected=existing.normalize(name).replace("株式会社","")
    if not any(expected in line for line in lines[:10]):
        raise ValueError("PDF会社名の不一致")
    return "correction" if correction else "unknown"


def verify_new(url,event,name,stamp):
    source=existing.SOURCES[event.code]
    safe=existing.official_pdf_url(url, source)
    period=existing.expected_period(event,source.month)
    if not period:
        raise ValueError("基準期が確定できません")
    pdf=existing.download(safe,{urlsplit(safe).netloc},{"application/pdf"},
                          existing.PDF_LIMIT,check_url=lambda target:existing.official_pdf_url(target,source))
    correction=checked_cover(pdf,event,name,period)
    year,month,kind=period
    label="" if kind=="本" else f"第{kind[0]}四半期"
    return {"publication_date":event.day.isoformat(),"fiscal_period":f"{year}年{month}月期{label}",
            "pdf_url":safe,"last_updated_at":stamp,"correction_status":correction}


def build(html,revision,now,reviewed,*,verify=verify_new):
    events,docs=existing.read_calendar(html)
    if not events or not set(docs)<=set(events):
        raise ValueError("資料リンクとカレンダー日付・銘柄の不一致")
    names={}
    for raw in existing.template(html,"RAW")[1].splitlines():
        day,code,name,*_=raw.split("|")
        names[day,code]=name
    pinned={}
    for row in reviewed:
        key=(row["code"],row["publication_date"],row["document_type"])
        if key in pinned:
            raise ValueError("確認済み資料の重複")
        pinned[key]=row
    stamp=now.astimezone(timezone.utc).isoformat()
    output=[]
    for key,event in sorted(events.items()):
        day=event.day.isoformat()
        name=names[key]
        for kind,url in zip(("earnings_release","presentation"),docs.get(key,("","")),strict=True):
            if kind=="presentation" and not url:
                continue
            status="unverified_link" if url else "not_listed"
            row={"code":event.code,"company_name":name,"calendar_date":day,"calendar_period":event.kind,
                 "publication_date":None,"fiscal_period":None,"document_type":kind,"pdf_url":None,
                 "official_ir_url":IR.get(event.code),"correction_status":"unknown",
                 "last_updated_at":None,"document_status":status}
            match=pinned.get((event.code,day,kind))
            if match and match["pdf_url"]==url:
                period=existing.report_title(match["fiscal_period"]+"決算短信")
                if match["company_name"]!=name or not period or period[2]!=event.kind:
                    raise ValueError("確認済み資料と銘柄・決算期の不一致")
                row.update({field:match[field] for field in ("publication_date","fiscal_period","pdf_url","last_updated_at")})
                row["document_status"]="verified"
            elif (url.startswith("https://") and kind=="earnings_release" and event.code in existing.SOURCES):
                try:
                    row.update(verify(url,event,name,stamp))
                except (OSError,ValueError,TimeoutError) as exc:
                    raise ValueError(f"verified source retrieval failed for calendar code {event.code}") from exc
                row["document_status"]="verified"
            output.append(row)
    seen=set()
    for row in output:
        if url:=row["pdf_url"]:
            if url in seen:
                raise ValueError("確認済みPDFの重複")
            seen.add(url)
    result={"schema_version":1,"calendar_year":existing.CALENDAR_YEAR,"calendar_years":sorted({int(row["calendar_date"][:4])for row in output}),"generated_at":stamp,
            "stale_after":(now+timedelta(hours=96)).astimezone(timezone.utc).isoformat(),
            "source_revision":revision,"documents":output}
    validator=Draft202012Validator(json.loads(SCHEMA.read_text()),format_checker=FormatChecker())
    if not validator.is_valid(result):
        raise ValueError("公開JSONスキーマ違反")
    return result


def publish(output,data):
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=output.parent,mode="w",encoding="utf-8",delete=False) as f:
        path=Path(f.name)
        try:
            json.dump(data,f,ensure_ascii=False,separators=(",",":"),allow_nan=False)
            f.write("\n")
            f.flush()
            path.chmod(0o644)
            os.replace(path,output)
        finally:
            path.unlink(missing_ok=True)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--index",type=Path,default=ROOT/"index.html")
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--revision",required=True)
    a=p.parse_args()
    result=build(a.index.read_text(),a.revision,datetime.now(timezone.utc),json.loads(REVIEWED.read_text()))
    publish(a.output,result)
    print(f"Public earnings JSON: {len(result['documents'])} records")


if __name__=="__main__":
    main()
