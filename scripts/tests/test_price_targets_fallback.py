"""목표주가(build_us_price_targets.py) — Nasdaq 이 멈췄을 때 Yahoo 전환. 오프라인."""
import sys

import build_us_price_targets as pt


def run(monkeypatch, old, looked):
    saved = {}
    calls = []
    monkeypatch.setattr(pt, "universe", lambda top: list("ABCDEFGH"))
    monkeypatch.setattr(pt, "load_shards", lambda *a: {k: dict(v) for k, v in old.items()})
    monkeypatch.setattr(pt, "write_shards", lambda d, p, n, r: (saved.update(r), (["x"], {}))[1])
    monkeypatch.setattr(pt, "write_data", lambda j, js, name, payload, **k: saved.update(_index=payload))
    monkeypatch.setattr(pt, "load_json", lambda p, d: d)
    monkeypatch.setattr(pt.time, "sleep", lambda s: None)

    def down(t, retries=3):
        calls.append(t)
        raise TimeoutError("timed out")
    monkeypatch.setattr(pt, "fetch", down)
    monkeypatch.setattr(pt.YahooTargets, "lookup", lambda self, t: looked(t))
    monkeypatch.setattr(sys, "argv", ["x"])
    return pt.main(), saved, calls


def test_switches_to_yahoo_and_keeps_history(monkeypatch):
    old = {"A": {"lo": 1, "avg": 2.0, "hi": 3, "n": 5, "hist": [["2026-11", 1, 2, 2]], "th": [["2026-12-01", 1, 2.0, 3, 5]], "asOf": "2026-12-01"},
           "B": {"lo": 1, "avg": 9.0, "hi": 10, "asOf": "2026-12-01"}, "C": {"avg": 7.0, "asOf": "2026-12-01"}}

    def looked(t):
        if t == "B":
            return "ok", {"n": 3, "buy": 3, "hold": 0, "sell": 0, "src": "yahoo"}   # 달러 목표가 없음
        if t == "C":
            return "none", None
        return "ok", {"lo": 4, "avg": 5.0, "hi": 6, "n": 7, "src": "yahoo"}
    code, saved, calls = run(monkeypatch, old, looked)
    assert code == 0 and calls == list("ABCD")            # 네 종목 연속 실패 뒤 전환
    assert saved["A"]["avg"] == 5.0 and saved["A"]["src"] == "yahoo"
    assert saved["A"]["th"] == old["A"]["th"] and saved["A"]["hist"] == old["A"]["hist"]
    assert saved["B"] == old["B"] and saved["C"] == old["C"]
    assert saved["_index"]["changes"] == [] and saved["_index"]["yahooFallback"] == 6


def test_both_sources_down_writes_nothing(monkeypatch):
    code, saved, _ = run(monkeypatch, {"A": {"avg": 1.0}}, lambda t: ("fail", None))
    assert code == 1 and saved == {}
