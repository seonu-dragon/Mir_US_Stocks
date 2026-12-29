#!/usr/bin/env python3
"""공매도 잔고(Short Interest) — FINRA 공개 데이터 API.

FINRA 격주 공매도 잔고(consolidatedShortInterest, 키 없음)를 결제일 단위로 한 번에 받는다.
2026-12-17 무렵부터 api.nasdaq.com 이 응답하지 않아 원출처로 바꿨다(그전엔 종목별 700번 호출).
NYSE 등 전 거래소 종목이 들어온다. 잔고일수(Days to Cover)가 높을수록 숏 커버에 오래 걸려 숏스퀴즈 가능성이 크다.
데이터가 한 달에 두 번만 갱신되므로 워크플로우는 주간 실행으로 충분하다.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import sec_client as sec  # noqa: E402  (kst_now_str / write_data / git_publish 재사용)
from briefing_store import repository_publish_lock  # noqa: E402

OUT_JSON = ROOT / "data" / "short_interest.json"
OUT_JS = ROOT / "data" / "short_interest.js"
SNAPSHOT = ROOT / "data" / "market_snapshot.json"

API_URL = "https://api.finra.org/data/group/otcMarket/name/consolidatedShortInterest"
PAGE = 5000              # API 가 허용하는 최대 행 수
LOOKBACK_DAYS = 60       # 최신 결제일을 찾을 때 거슬러 갈 일수(격주 공시 + 약 2주 뒤 공개)
PROBE_SYMBOL = "AAPL"    # 결제일 확인용 — 빠질 일이 없는 종목
MIN_MATCH_RATIO = 0.5    # 대상의 절반도 못 찾으면 소스 이상으로 본다
FIELDS = ["symbolCode", "settlementDate", "currentShortPositionQuantity", "previousShortPositionQuantity",
          "averageDailyVolumeQuantity", "daysToCoverQuantity", "stockSplitFlag"]

MAX_ROWS = 1500


def finra_post(body: dict) -> tuple[list, int | None]:
    """FINRA 공개 데이터 API(키 없음) → (행, 전체 행 수)."""
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(API_URL, data=json.dumps(body).encode("utf-8"),
                                         headers={"Content-Type": "application/json", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=60) as r:
                raw = r.read()
                total = r.headers.get("record-total")
            rows = json.loads(raw) if raw.strip() else []
            if not isinstance(rows, list):
                raise ValueError(f"응답 형식이 다르다: {str(rows)[:200]}")
            return rows, int(total) if total and total.isdigit() else None
        except Exception as exc:
            last = exc
            if attempt < 2:
                sec.backoff_sleep(attempt + 1, base=2.0, cap=20.0)
    raise RuntimeError(f"FINRA 요청 실패: {last}")


def latest_settlement(today: date, post=finra_post) -> str:
    """가장 최근에 공개된 결제일(ISO). 없으면 ''."""
    rows, _ = post({
        "limit": 20, "fields": ["symbolCode", "settlementDate"],
        "compareFilters": [{"compareType": "EQUAL", "fieldName": "symbolCode", "fieldValue": PROBE_SYMBOL}],
        "dateRangeFilters": [{"fieldName": "settlementDate",
                              "startDate": (today - timedelta(days=LOOKBACK_DAYS)).isoformat(),
                              "endDate": today.isoformat()}],
    })
    return max((str(r.get("settlementDate") or "") for r in rows), default="")


def fetch_settlement(settle: str, post=finra_post) -> dict[str, dict]:
    """그 결제일의 전 종목 {심볼: 행}. 받은 수가 전체 수와 다르면 예외(일부만 싣지 않는다)."""
    rows: list = []
    total = None
    while True:
        page, total = post({
            "limit": PAGE, "offset": len(rows), "fields": FIELDS,
            "compareFilters": [{"compareType": "EQUAL", "fieldName": "settlementDate", "fieldValue": settle}],
        })
        rows += page
        if len(page) < PAGE:
            break
    if total is not None and len(rows) != total:
        raise RuntimeError(f"FINRA 행 수 불일치: {len(rows)} / {total}")
    return {str(r.get("symbolCode") or "").upper(): r for r in rows}


def _num(s):
    try:
        return float(str(s).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def universe(top):
    snap = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    stocks = [s for s in (snap.get("stocks") or []) if s.get("sector") != "EXCHANGE TRADED FUNDS"]
    stocks.sort(key=lambda s: float(s.get("marketCapB") or 0), reverse=True)
    if top and top > 0:
        stocks = stocks[:top]
    return [(str(s["ticker"]).upper(), s.get("company") or "") for s in stocks if s.get("ticker")]


def finra_symbol(ticker: str) -> str:
    """BRK.B → BRKB (FINRA 는 주식 클래스를 구분 기호 없이 붙여 쓴다)."""
    return str(ticker).upper().replace(".", "").replace("/", "").replace("-", "")


def make_row(ticker: str, company: str, rec: dict) -> dict | None:
    shares = _num(rec.get("currentShortPositionQuantity"))
    dtc = _num(rec.get("daysToCoverQuantity"))
    if dtc is not None and dtc >= 999:  # 거래량이 0 일 때 넣는 채움값
        dtc = None
    if shares is None and dtc is None:
        return None
    prev = _num(rec.get("previousShortPositionQuantity"))
    # 분할 표시가 있으면 직전 잔고와 주식 수 기준이 다를 수 있어 증감률을 비운다.
    change = round((shares / prev - 1) * 100, 1) if prev and shares is not None and not rec.get("stockSplitFlag") else None
    return {
        "ticker": ticker,
        "company": company,
        "shortShares": shares,
        "daysToCover": dtc,
        "avgVolume": _num(rec.get("averageDailyVolumeQuantity")),
        "changePct": change,
        "settlementDate": str(rec.get("settlementDate") or ""),
    }


def build(top, today: date | None = None, post=finra_post):
    rows = []
    tickers = universe(top)
    print(f"  대상 종목: {len(tickers)}")
    latest_settle = latest_settlement(today or datetime.now(timezone.utc).date(), post)
    if not latest_settle:
        raise RuntimeError("FINRA 최신 결제일을 찾지 못했다")
    table = fetch_settlement(latest_settle, post)
    print(f"  FINRA {latest_settle}: {len(table)}종목")
    for ticker, company in tickers:
        rec = table.get(finra_symbol(ticker))
        row = make_row(ticker, company, rec) if rec else None
        if row:
            rows.append(row)
    if len(rows) < len(tickers) * MIN_MATCH_RATIO:
        raise RuntimeError(f"대상 {len(tickers)}종목 중 {len(rows)}종목만 찾았다 — 소스 이상")

    rows.sort(key=lambda r: (r.get("daysToCover") or 0), reverse=True)
    rows = rows[:MAX_ROWS]
    payload = {
        "updatedAtKst": sec.kst_now_str(),
        "settlementDate": latest_settle,
        "count": len(rows),
        "source": "FINRA Short Interest",
        "note": "격주 공시. 잔고일수(Days to Cover)=공매도주식수÷평균거래량. 높을수록 숏 커버 부담↑.",
        "rows": rows,
    }
    print(f"  완료: {len(rows)}종목 (기준일 {latest_settle})")
    return payload


def main():
    ap = argparse.ArgumentParser(description="공매도 잔고 수집 (FINRA)")
    ap.add_argument("--top", type=int, default=700, help="시총 상위 N 종목")
    ap.add_argument("--push", action="store_true", default=False)
    ap.add_argument("--no-push", action="store_true")
    args = ap.parse_args()
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    print("=== 공매도 잔고 수집 시작 ===")
    try:
        payload = build(args.top)
    except RuntimeError as exc:
        print(f"  [실패] {exc} — 기존 파일 유지")
        return 1
    if not payload["rows"]:
        print("  [경고] 수집 0건 — 기존 파일 유지(덮어쓰지 않음)")
        return 1
    with repository_publish_lock(ROOT):
        sec.write_data(OUT_JSON, OUT_JS, "SHORT_INTEREST", payload)
        print(f"Wrote {OUT_JSON} — {payload['count']} rows")
        if args.push and not args.no_push:
            if not sec.git_publish(["data/short_interest.json", "data/short_interest.js"],
                                   "short interest"):
                print("[중단] 공매도 잔고 push 실패 — 발행되지 않았다")
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
