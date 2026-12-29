#!/usr/bin/env python3
"""미국 액면분할·병합 일정 — Nasdaq 분할 캘린더 API(api/calendar/splits, 키 없음).

Nasdaq 은 오늘 기준 앞뒤 2~3주의 분할 일정(종목·회사명·비율·효력일)을 한 번에 준다. 응답 창이
짧아서 지난 일정은 다음 실행 때 빠지므로, 기존 산출물과 (티커, 효력일)로 합쳐 지난 60일까지
남긴다(통합 캘린더에서 지난주 분할도 보이게). 같은 키는 새 응답 값으로 덮는다(비율 정정).

Nasdaq 이 응답하지 않으면(2026-12-17~ Actions 에서 api.nasdaq.com 전체가 시간 초과) Yahoo 분할 일정으로
대신한다. Yahoo 는 전 세계 상장분이 섞여 오므로 우리 스냅샷에 있는 종목만 남기고, **ETF 분할은 거의 없다**.
기존(Nasdaq) 기록과 같은 분할이 며칠 어긋나 있으면 기존 기록을 남긴다(2026-10-21~12-16 대조: 스냅샷 종목
164건 중 136건이 날짜·비율까지 같음).

비율 'A : B' 는 B주가 A주가 된다는 뜻이다 — '3 : 1' 은 1주가 3주(정분할), '1 : 10' 은 10주가
1주(병합·역분할). factor = A/B(1 보다 크면 정분할).

실행: py scripts/build_us_splits.py [--push]
출력: data/us_splits.json + .js (window.US_SPLITS)
"""
from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

if sys.platform == "win32":
    for _s in (sys.stdout, sys.stderr):
        try:
            _s.reconfigure(encoding="utf-8")
        except Exception:
            pass

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

KST = ZoneInfo("Asia/Seoul")
NEW_YORK = ZoneInfo("America/New_York")
OUT_JSON = ROOT / "data" / "us_splits.json"
OUT_JS = ROOT / "data" / "us_splits.js"
API_URL = "https://api.nasdaq.com/api/calendar/splits"
KEEP_PAST_DAYS = 60
SNAPSHOT = ROOT / "data" / "market_snapshot.json"
YAHOO_URL = "https://query1.finance.yahoo.com/v1/finance/visualization?lang=en-US&region=US&crumb="
YAHOO_FIELDS = ["ticker", "companyshortname", "startdatetime", "old_share_worth", "share_worth"]
YAHOO_PAGE = 250
YAHOO_BACK_DAYS = 21       # Nasdaq 창(앞뒤 2~3주)과 비슷하게 — 끊긴 동안의 분할도 메운다
YAHOO_AHEAD_DAYS = 30
SAME_SPLIT_DAYS = 5        # 두 소스가 같은 분할의 효력일을 며칠 다르게 적는 폭
NASDAQ_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate",
    "Origin": "https://www.nasdaq.com",
    "Referer": "https://www.nasdaq.com/",
}
RATIO_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(?::|-for-|/)\s*(\d+(?:\.\d+)?)\s*$", re.I)


def now_kst() -> datetime:
    return datetime.now(KST)


def parse_ratio(text):
    """'3 : 1' → (3.0, 1.0, factor 3.0). 못 읽으면 None."""
    m = RATIO_RE.match(str(text or ""))
    if not m:
        return None
    a, b = float(m.group(1)), float(m.group(2))
    if a <= 0 or b <= 0 or a == b:
        return None
    return a, b, a / b


def parse_date(text):
    """'11/05/2026' → '2026-11-05'. 못 읽으면 None."""
    try:
        return datetime.strptime(str(text or "").strip(), "%m/%d/%Y").date().isoformat()
    except ValueError:
        return None


def _num_text(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else f"{v:g}"


def parse_rows(payload) -> list[dict]:
    """Nasdaq 응답 → [{ticker, name, ratio, factor, kind, date}]. 읽을 수 없는 행은 버린다."""
    rows = ((payload or {}).get("data") or {}).get("rows") or []
    out = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        ticker = str(r.get("symbol") or "").strip().upper()
        iso = parse_date(r.get("executionDate"))
        ratio = parse_ratio(r.get("ratio"))
        if not ticker or not iso or not ratio:
            continue
        a, b, factor = ratio
        out.append({
            "ticker": ticker,
            "name": str(r.get("name") or "").strip(),
            "ratio": f"{_num_text(a)}:{_num_text(b)}",
            "factor": round(factor, 6),
            "kind": "forward" if factor > 1 else "reverse",
            "date": iso,
        })
    return out


def merge(prev_rows, new_rows, today: date) -> list[dict]:
    """(티커, 효력일)로 합친다 — 새 응답이 이기고, 효력일이 KEEP_PAST_DAYS 보다 오래된 것은 버린다."""
    cutoff = (today - timedelta(days=KEEP_PAST_DAYS)).isoformat()
    by_key = {}
    for r in list(prev_rows or []) + list(new_rows or []):
        if not isinstance(r, dict) or not r.get("ticker") or not r.get("date"):
            continue
        by_key[(r["ticker"], r["date"])] = r
    rows = [r for r in by_key.values() if r["date"] >= cutoff]
    rows.sort(key=lambda r: (r["date"], r["ticker"]))
    return rows


def parse_yahoo_rows(rows, universe) -> list[dict]:
    """Yahoo 분할 행 [티커, 이름, 시각(UTC), 옛 주식 수, 새 주식 수] → parse_rows 와 같은 모양. universe 밖은 버린다."""
    out = []
    for r in rows or []:
        try:
            symbol, name, stamp, old, new = r
            ticker = str(symbol or "").strip().upper().replace("-", ".")
            old, new = float(old), float(new)
            # 05:00Z = 뉴욕 자정이라 뉴욕 날짜로 읽는다
            iso = datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).astimezone(NEW_YORK).date().isoformat()
        except (TypeError, ValueError):
            continue
        if ticker not in universe or old <= 0 or new <= 0 or old == new:
            continue
        factor = new / old
        out.append({
            "ticker": ticker,
            "name": str(name or "").strip(),
            "ratio": f"{_num_text(new)}:{_num_text(old)}",
            "factor": round(factor, 6),
            "kind": "forward" if factor > 1 else "reverse",
            "date": iso,
        })
    return out


def drop_known(rows, prev_rows) -> list[dict]:
    """기존 기록에 같은 종목의 분할이 SAME_SPLIT_DAYS 안에 있으면 뺀다 — 같은 분할이 두 줄로 보이지 않게."""
    known: dict[str, list[date]] = {}
    for r in prev_rows or []:
        try:
            known.setdefault(r["ticker"], []).append(date.fromisoformat(r["date"]))
        except (KeyError, TypeError, ValueError):
            continue
    return [r for r in rows
            if not any(abs((date.fromisoformat(r["date"]) - d).days) <= SAME_SPLIT_DAYS for d in known.get(r["ticker"], []))]


def load_universe() -> set[str]:
    snap = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    return {str(s["ticker"]).upper() for s in snap.get("stocks") or [] if s.get("ticker")}


def fetch_yahoo(today: date) -> list:
    """Yahoo 분할 일정의 원본 행 전부. 인증 실패·형식 이상은 예외."""
    from build_options_stats import UA, Yahoo
    y = Yahoo()
    if not y.auth():
        raise RuntimeError("Yahoo 크럼 인증 실패")
    rows: list = []
    while True:
        body = {
            "entityIdType": "SPLITS", "sortField": "startdatetime", "sortType": "ASC",
            "includeFields": YAHOO_FIELDS, "size": YAHOO_PAGE, "offset": len(rows),
            "query": {"operator": "and", "operands": [
                {"operator": "gte", "operands": ["startdatetime", (today - timedelta(days=YAHOO_BACK_DAYS)).isoformat()]},
                {"operator": "lte", "operands": ["startdatetime", (today + timedelta(days=YAHOO_AHEAD_DAYS)).isoformat()]},
            ]},
        }
        req = urllib.request.Request(YAHOO_URL + urllib.parse.quote(y.crumb), data=json.dumps(body).encode("utf-8"),
                                     headers={**UA, "Content-Type": "application/json"})
        with y.op.open(req, timeout=25) as r:
            result = json.loads(r.read())["finance"]["result"][0]
        page = result["documents"][0]["rows"]
        rows += page
        if not page or len(rows) >= result["total"]:
            return rows


def fetch(attempts: int = 2):
    last = None
    for i in range(attempts):
        try:
            req = urllib.request.Request(API_URL, headers=NASDAQ_HEADERS)
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
            payload = json.loads(raw)
            if not isinstance((payload.get("data") or {}).get("rows"), list):
                raise ValueError(f"응답 형식이 다르다: {str(payload)[:200]}")
            return payload
        except Exception as exc:  # 일시 장애는 몇 번 다시
            last = exc
            time.sleep(5 * (i + 1))
    raise RuntimeError(last)


def load_prev() -> dict:
    try:
        return json.loads(OUT_JSON.read_text(encoding="utf-8"))
    except Exception:
        return {}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--push", action="store_true")
    args = ap.parse_args()
    today = now_kst().date()
    prev = load_prev()
    try:
        payload = fetch()
        fresh = parse_rows(payload)
        # Yahoo 로 메운 기록과 효력일이 며칠 다르면 Nasdaq 쪽만 남긴다
        prev["rows"] = drop_known(prev.get("rows") or [], fresh)
        source, as_of = "Nasdaq 분할 캘린더", str(((payload.get("data") or {}).get("asOf")) or "")
    except Exception as exc:
        print(f"[경고] Nasdaq 분할 캘린더 조회 실패 — Yahoo 로 대신한다(ETF 분할은 빠짐): {exc}", file=sys.stderr)
        try:
            found = parse_yahoo_rows(fetch_yahoo(today), load_universe())
        except Exception as exc2:
            print(f"[error] Yahoo 분할 일정도 실패 — 기존 파일 유지: {exc2}", file=sys.stderr)
            return 1
        # 앞뒤 7주에 우리 종목 분할이 하나도 없는 일은 없다 — 형식이 바뀐 것으로 본다.
        if not found:
            print("[error] Yahoo 분할 일정에 우리 종목이 0건 — 기존 파일 유지", file=sys.stderr)
            return 1
        fresh = drop_known(found, prev.get("rows"))
        source, as_of = "Yahoo 분할 일정(ETF 제외)", today.isoformat()
    rows = merge(prev.get("rows"), fresh, today)
    upcoming = [r for r in rows if r["date"] >= today.isoformat()]
    out = {
        "updatedAtKst": now_kst().strftime("%Y-%m-%d %H:%M KST"),
        "source": source,
        "asOf": as_of,
        "count": len(rows),
        "upcoming": len(upcoming),
        "rows": rows,
    }
    print(f"분할 일정({source}): 새로 {len(fresh)}건 → 합친 {len(rows)}건(다가오는 {len(upcoming)}건, "
          f"정분할 {sum(1 for r in upcoming if r['kind'] == 'forward')} · 병합 {sum(1 for r in upcoming if r['kind'] == 'reverse')})")
    from sec_client import write_data
    # 조회는 성공했는데 일정이 0건인 주도 있을 수 있다 — 응답 형식이 맞았으면 쓴다.
    write_data(OUT_JSON, OUT_JS, "US_SPLITS", out, indent=None, allow_empty=True)
    if args.push:
        from sec_client import git_publish
        rel = [str(p.relative_to(ROOT)).replace("\\", "/") for p in (OUT_JSON, OUT_JS)]
        if not git_publish(rel, "US splits calendar"):
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
