import asyncio
import time
from datetime import datetime, timedelta, timezone

from app.services import news_filter as nf


def _set_events(dts, weeks=("this",)):
    nf._STATE.update({
        "events": [{"title": "FOMC", "impact": "High", "dt_utc": d} for d in dts],
        "ok_at": time.time(), "weeks": set(weeks), "next_try": time.time() + 3600,
        "loaded_db": True, "err": "",
    })


def test_xml_parse_usd_high_in_new_york_time():
    xml = (b'<?xml version="1.0"?><weeklyevents><event><title>CPI m/m</title><country>USD</country>'
           b'<date><![CDATA[01-13-2027]]></date><time><![CDATA[8:30am]]></time>'
           b'<impact><![CDATA[High]]></impact></event>'
           b'<event><title>Holiday</title><country>USD</country><date>01-13-2027</date>'
           b'<time>All Day</time><impact>High</impact></event></weeklyevents>')
    ev = nf._parse_xml(xml)
    assert len(ev) == 1 and ev[0]["title"] == "CPI m/m"
    # 08:30 ET (EST, UTC-5) = 13:30 UTC
    assert ev[0]["dt_utc"] == datetime(2027, 1, 13, 13, 30, tzinfo=timezone.utc)


def test_json_parse_filters_usd_high():
    raw = ('[{"title":"NFP","country":"USD","impact":"High","date":"2027-01-08T08:30:00-05:00"},'
           '{"title":"X","country":"EUR","impact":"High","date":"2027-01-08T08:30:00-05:00"}]')
    ev = nf._parse_json(raw)
    assert [e["title"] for e in ev] == ["NFP"]


def test_blocks_15_min_before_and_after_event():
    now = datetime.now(timezone.utc)
    _set_events([now + timedelta(minutes=10)])
    blocked, why = asyncio.run(nf.is_news_blocked("XAUUSDT"))
    assert blocked and "FOMC" in why
    _set_events([now - timedelta(minutes=5)])
    assert asyncio.run(nf.is_news_blocked("XAUUSDT"))[0] is True
    _set_events([now + timedelta(hours=3)])
    assert asyncio.run(nf.is_news_blocked("XAUUSDT"))[0] is False


def test_unavailable_calendar_warns_but_does_not_block(monkeypatch):
    nf._STATE.update({"events": [], "ok_at": 0.0, "weeks": set(), "next_try": 0.0, "loaded_db": True})

    async def boom():
        return [], set(), "ff_calendar_thisweek.json=429"
    monkeypatch.setattr(nf, "_fetch_all", boom)
    blocked, why = asyncio.run(nf.is_news_blocked("XAUUSDT"))
    assert blocked is False  # v17: faqat ogohlantirish, savdo to'xtamaydi


def test_429_backoff_does_not_hammer(monkeypatch):
    nf._STATE.update({"events": [], "ok_at": 0.0, "weeks": set(), "next_try": 0.0, "loaded_db": True})
    calls = {"n": 0}

    async def limited():
        calls["n"] += 1
        return [], set(), "ff_calendar_thisweek.json=429"
    monkeypatch.setattr(nf, "_fetch_all", limited)
    for _ in range(5):
        asyncio.run(nf.refresh_news())
    assert calls["n"] == 1


def test_schedule_card_has_market_and_news():
    now = datetime.now(timezone.utc)
    _set_events([now + timedelta(hours=2)], weeks=("this", "next"))
    txt = asyncio.run(nf.format_news_schedule())
    assert "OLTIN (XAUUSD) BOZORI" in txt
    assert "Haftalik jadval" in txt
    assert "Ochiladi" in txt and "Yopiladi" in txt
    assert "FOMC" in txt


def test_v19_xoomar_primary_parse():
    doc = {"data": [
        {"source": "bls", "eventName": "Nonfarm Payrolls", "importance": "high",
         "scheduledAt": "2027-01-08T13:30:00.000Z"},
        {"source": "x", "eventName": "Low thing", "importance": "low",
         "scheduledAt": "2027-01-08T13:30:00.000Z"},
    ]}
    ev = nf._parse_xoomar(doc)
    assert [e["title"] for e in ev] == ["Nonfarm Payrolls"]
    assert ev[0]["dt_utc"] == datetime(2027, 1, 8, 13, 30, tzinfo=timezone.utc)
    src = open("app/services/news_filter.py", encoding="utf-8").read()
    assert "_PRIMARY = \"https://xoomar.com" in src
