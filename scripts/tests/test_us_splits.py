"""미국 액면분할 일정(build_us_splits.py) 테스트. 오프라인."""
from datetime import date

import build_us_splits as sp


def test_parse_ratio_forward_reverse_and_junk():
    assert sp.parse_ratio("3 : 1") == (3.0, 1.0, 3.0)
    assert sp.parse_ratio("1:10")[2] == 0.1
    assert sp.parse_ratio("5-for-4")[2] == 1.25
    assert sp.parse_ratio("3:2")[2] == 1.5
    for bad in ("", None, "abc", "0:1", "1:1", "3 : "):
        assert sp.parse_ratio(bad) is None


def test_parse_rows_keeps_only_readable_rows():
    payload = {"data": {"rows": [
        {"symbol": "soxx", "name": " iShares SOX ", "ratio": "3:1", "executionDate": "11/05/2026"},
        {"symbol": "LU", "name": "Lufax", "ratio": "1 : 10", "executionDate": "10/23/2026"},
        {"symbol": "", "name": "x", "ratio": "2:1", "executionDate": "10/23/2026"},
        {"symbol": "BAD", "name": "x", "ratio": "?", "executionDate": "10/23/2026"},
        {"symbol": "BAD2", "name": "x", "ratio": "2:1", "executionDate": "2026-10-23"},
        "junk",
    ]}}
    rows = sp.parse_rows(payload)
    assert rows == [
        {"ticker": "SOXX", "name": "iShares SOX", "ratio": "3:1", "factor": 3.0, "kind": "forward", "date": "2026-11-05"},
        {"ticker": "LU", "name": "Lufax", "ratio": "1:10", "factor": 0.1, "kind": "reverse", "date": "2026-10-23"},
    ]
    assert sp.parse_rows({}) == [] and sp.parse_rows(None) == []


def test_merge_keeps_recent_past_and_lets_new_win():
    today = date(2026, 10, 22)
    prev = [
        {"ticker": "OLD", "date": "2026-07-01", "ratio": "2:1"},      # 60일 넘음 → 버림
        {"ticker": "PAST", "date": "2026-10-01", "ratio": "2:1"},     # 지난 일정 → 유지
        {"ticker": "SOXX", "date": "2026-11-05", "ratio": "2:1"},     # 새 응답이 덮음
        {"ticker": "", "date": "2026-11-05"},
    ]
    new = [{"ticker": "SOXX", "date": "2026-11-05", "ratio": "3:1"}, {"ticker": "LU", "date": "2026-10-23", "ratio": "1:10"}]
    rows = sp.merge(prev, new, today)
    assert [(r["ticker"], r["date"]) for r in rows] == [("PAST", "2026-10-01"), ("LU", "2026-10-23"), ("SOXX", "2026-11-05")]
    assert rows[-1]["ratio"] == "3:1"


YAHOO_ROWS = [
    ["CENN", "Cenntro Inc", "2026-12-14T05:00:00.000Z", 25, 1],
    ["BRK-B", "Berkshire", "2026-12-21T05:00:00.000Z", 1, 3],
    ["HMIA.F", "Hermes", "2026-12-14T05:00:00.000Z", 1, 5],     # 우리 종목 아님
    ["ZERO", "x", "2026-12-14T05:00:00.000Z", 1, 0],
    ["SAME", "x", "2026-12-14T05:00:00.000Z", 1, 1],
    ["NULL", "x", None, 1, 2],
    "junk",
]
UNIVERSE = {"CENN", "BRK.B", "ZERO", "SAME", "NULL"}


def test_parse_yahoo_rows_direction_date_and_universe():
    assert sp.parse_yahoo_rows(YAHOO_ROWS, UNIVERSE) == [
        {"ticker": "CENN", "name": "Cenntro Inc", "ratio": "1:25", "factor": 0.04, "kind": "reverse", "date": "2026-12-14"},
        {"ticker": "BRK.B", "name": "Berkshire", "ratio": "3:1", "factor": 3.0, "kind": "forward", "date": "2026-12-21"},
    ]


def test_drop_known_only_near_dates_of_same_ticker():
    prev = [{"ticker": "A", "date": "2026-12-10"}, {"date": "x"}]
    rows = [{"ticker": "A", "date": "2026-12-11"}, {"ticker": "A", "date": "2026-12-28"}, {"ticker": "B", "date": "2026-12-10"}]
    assert sp.drop_known(rows, prev) == rows[1:]


def _run_main(monkeypatch, tmp_path, *, nasdaq, yahoo, prev=()):
    import json
    import sys
    out = tmp_path / "us_splits.json"
    out.write_text(json.dumps({"updatedAtKst": "2026-12-17", "rows": list(prev)}), encoding="utf-8")
    monkeypatch.setattr(sp, "OUT_JSON", out)
    monkeypatch.setattr(sp, "OUT_JS", tmp_path / "us_splits.js")
    monkeypatch.setattr(sp, "now_kst", lambda: sp.datetime(2026, 12, 29, 6, 40, tzinfo=sp.KST))
    monkeypatch.setattr(sp, "load_universe", lambda: UNIVERSE)

    def give(value):
        def _f(*_a):
            if isinstance(value, Exception):
                raise value
            return value
        return _f
    monkeypatch.setattr(sp, "fetch", give(nasdaq))
    monkeypatch.setattr(sp, "fetch_yahoo", give(yahoo))
    monkeypatch.setattr(sys, "argv", ["build_us_splits.py"])
    return sp.main(), json.loads(out.read_text(encoding="utf-8"))


def test_main_falls_back_to_yahoo_and_keeps_nasdaq_record(monkeypatch, tmp_path):
    prev = [{"ticker": "CENN", "date": "2026-12-15", "ratio": "1:25", "factor": 0.04, "kind": "reverse", "name": "C"}]
    code, d = _run_main(monkeypatch, tmp_path, nasdaq=TimeoutError("t"), yahoo=YAHOO_ROWS, prev=prev)
    assert code == 0 and "Yahoo" in d["source"] and d["updatedAtKst"].startswith("2026-12-29")
    assert [(r["ticker"], r["date"]) for r in d["rows"]] == [("CENN", "2026-12-15"), ("BRK.B", "2026-12-21")]


def test_main_keeps_file_when_both_sources_fail_or_yahoo_is_empty(monkeypatch, tmp_path):
    for yahoo in (RuntimeError("x"), []):
        code, d = _run_main(monkeypatch, tmp_path, nasdaq=TimeoutError("t"), yahoo=yahoo)
        assert code == 1 and d["updatedAtKst"] == "2026-12-17"


def test_main_prefers_nasdaq_when_it_recovers(monkeypatch, tmp_path):
    nasdaq = {"data": {"asOf": "x", "rows": [{"symbol": "CENN", "name": "C", "ratio": "1 : 25", "executionDate": "12/15/2026"}]}}
    prev = [{"ticker": "CENN", "date": "2026-12-14", "ratio": "1:25"}, {"ticker": "BRK.B", "date": "2026-12-21", "ratio": "3:1"}]
    code, d = _run_main(monkeypatch, tmp_path, nasdaq=nasdaq, yahoo=RuntimeError("안 불러야 한다"), prev=prev)
    assert code == 0 and d["source"].startswith("Nasdaq")
    assert [(r["ticker"], r["date"]) for r in d["rows"]] == [("CENN", "2026-12-15"), ("BRK.B", "2026-12-21")]
