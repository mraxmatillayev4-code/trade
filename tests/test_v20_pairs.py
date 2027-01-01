# -*- coding: utf-8 -*-
import asyncio
import pandas as pd

from app.services import pairs as P


class _FakeRest:
    def __init__(self, ok_syms):
        self.ok = set(ok_syms)

    async def get_klines(self, symbol, tf, n):
        if symbol not in self.ok:
            return pd.DataFrame()
        return pd.DataFrame({"close": [1.0]})


class _FakeCandles:
    def __init__(self, ok_syms):
        self.rest = _FakeRest(ok_syms)
        self.loaded = []

    def _rest_for(self, symbol):
        return self.rest

    async def load_symbol(self, symbol):
        self.loaded.append(symbol)


def _reset(ok=()):
    P._extra.clear()
    P._candles = _FakeCandles(ok)
    P._save_cb = None


def test_gold_always_first_and_protected():
    _reset()
    assert P.symbols() == ["XAUUSDT"]
    for alias in ("XAUUSDT", "XAUUSD", "xau/usd", "GOLD"):
        ok, _ = asyncio.run(P.remove(alias))
        assert not ok
    assert P.symbols()[0] == "XAUUSDT"


def test_add_validates_market_and_remove_works():
    _reset(ok={"BTCUSDT"})
    ok, _ = asyncio.run(P.add("btc"))
    assert ok and P.symbols() == ["XAUUSDT", "BTCUSDT"]
    assert P._candles.loaded == ["BTCUSDT"]
    ok, _ = asyncio.run(P.add("BTCUSDT"))
    assert not ok  # dublikat
    ok, _ = asyncio.run(P.add("NOSUCHUSDT"))
    assert not ok  # bozorda yo'q
    ok, _ = asyncio.run(P.remove("BTCUSDT"))
    assert ok and P.symbols() == ["XAUUSDT"]


def test_max_five_extra_pairs():
    names = ["AAAUSDT", "BBBUSDT", "CCCUSDT", "DDDUSDT", "EEEUSDT", "FFFUSDT"]
    _reset(ok=names)
    results = [asyncio.run(P.add(n))[0] for n in names]
    assert results == [True] * 5 + [False]
    assert len(P.extras()) == 5 and len(P.symbols()) == 6


def test_crypto_open_and_gold_uses_schedule():
    from datetime import datetime, timezone
    sat_night = datetime(2027, 1, 2, 12, 0, tzinfo=timezone.utc)  # shanba — oltin yopiq
    assert P.is_open("BTCUSDT", sat_night)[0] is True
    assert P.is_open("XAUUSDT", sat_night)[0] is False


def test_normalize():
    assert P.normalize(" eth/usd ") == "ETHUSD"
    assert P.normalize("btc") == "BTCUSDT"
    assert P.normalize("BTCUSDT") == "BTCUSDT"


def test_config_symbol_list_uses_pairs():
    src = open("app/core/config.py", encoding="utf-8").read()
    assert "_pairs.symbols()" in src
