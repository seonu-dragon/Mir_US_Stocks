"""공매도 잔고(build_short_interest.py) FINRA 수집 테스트. 오프라인."""
import json
from datetime import date

import pytest

import build_short_interest as si


def rec(sym, cur=110, prev=100, dtc=2.5, vol=44, split=None):
    return {"symbolCode": sym, "settlementDate": "2026-12-15", "currentShortPositionQuantity": cur,
            "previousShortPositionQuantity": prev, "averageDailyVolumeQuantity": vol,
            "daysToCoverQuantity": dtc, "stockSplitFlag": split}


def fake_post(rows, total=None, page=5000):
    def post(body):
        if body.get("dateRangeFilters"):
            return [{"symbolCode": "AAPL", "settlementDate": d} for d in ("2026-11-30", "2026-12-15", "2026-11-13")], 3
        off = body.get("offset", 0)
        return rows[off:off + page], len(rows) if total is None else total
    return post


def test_symbol_and_row():
    assert si.finra_symbol("BRK.B") == "BRKB"
    row = si.make_row("BRK.B", "Berkshire", rec("BRKB"))
    assert row["changePct"] == 10.0 and row["daysToCover"] == 2.5 and row["settlementDate"] == "2026-12-15"
    assert si.make_row("X", "", rec("X", split="S"))["changePct"] is None      # 분할이면 증감률을 비운다
    assert si.make_row("X", "", rec("X", dtc=999.99))["daysToCover"] is None    # 채움값
    assert si.make_row("X", "", rec("X", cur=None, dtc=None)) is None


def test_latest_settlement_is_max_iso_date():
    assert si.latest_settlement(date(2026, 12, 29), fake_post([])) == "2026-12-15"


def test_fetch_pages_and_rejects_partial(monkeypatch):
    monkeypatch.setattr(si, "PAGE", 2)
    rows = [rec(s) for s in ("A", "B", "C")]
    assert set(si.fetch_settlement("2026-12-15", fake_post(rows, page=2))) == {"A", "B", "C"}
    with pytest.raises(RuntimeError):
        si.fetch_settlement("2026-12-15", fake_post(rows, total=9, page=2))


def test_build_uses_top_universe_and_guards_low_match(monkeypatch, tmp_path):
    snap = tmp_path / "snap.json"
    snap.write_text(json.dumps({"stocks": [
        {"ticker": "AAPL", "company": "Apple", "marketCapB": 9}, {"ticker": "BRK.B", "company": "B", "marketCapB": 5},
        {"ticker": "SPY", "sector": "EXCHANGE TRADED FUNDS", "marketCapB": 99}]}), encoding="utf-8")
    monkeypatch.setattr(si, "SNAPSHOT", snap)
    p = si.build(700, date(2026, 12, 29), fake_post([rec("AAPL", dtc=1.2), rec("BRKB", dtc=4.0), rec("SPY")]))
    assert [r["ticker"] for r in p["rows"]] == ["BRK.B", "AAPL"] and p["settlementDate"] == "2026-12-15"
    with pytest.raises(RuntimeError):
        si.build(700, date(2026, 12, 29), fake_post([rec("ZZZ")]))


def test_nasdaq100_fallback_is_a_full_list():
    import update_data as ud
    assert len(ud.NASDAQ_100_FALLBACK) >= ud.NASDAQ_100_MIN_EXPECTED
