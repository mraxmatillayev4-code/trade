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


def test_base_and_same_symbol_across_broker_suffixes():
    assert P.base("BTCUSDm") == "BTCUSD"
    assert P.base("BTCUSDT") == "BTCUSD"
    assert P.base("XAUUSDm") == "XAUUSD"
    assert P.same_symbol("BTCUSDT", "BTCUSDm")
    assert not P.same_symbol("BTCUSDT", "ETHUSDm")


def test_tradable_only_gold_or_listed():
    _reset(ok={"BTCUSDT"})
    assert P.is_tradable("XAUUSD") and P.is_tradable("XAUUSDT")
    assert not P.is_tradable("BTCUSDT")
    asyncio.run(P.add("BTCUSDT"))
    assert P.is_tradable("BTCUSDm")
    assert not P.is_tradable("EURUSD")


def test_pip_sizes():
    assert P.pip_size("XAUUSDT") == 0.1
    assert P.pip_size("BTCUSDT") == 1.0
    assert P.pip_size("ETHUSDT") == 0.1
    from app.engine import sizing
    assert sizing.pip_size("XAUUSD") == 0.1
    assert sizing.pip_size("EURUSD") == 0.0001
    assert sizing.pip_size("USDJPY") == 0.01


def test_v22_btc_levels_not_forced_to_gold_pip():
    from app.engine import sizing
    # BTC SL 50 pip ($50) — 500 pip bo'lib rad etilmasligi kerak
    r = sizing.channel_signal_levels("BUY", 49300.0, 49250.0, [49330.0, 49350.0], symbol="BTCUSD")
    assert r["ok"], r
    r2 = sizing.sanitize_channel_levels("BUY", 49300.0, 49250.0, [49330.0, 49350.0], "BTCUSD")
    assert r2["ok"], r2
    # Oltin avvalgidek ishlaydi
    g = sizing.channel_signal_levels("SELL", 4600.0, 4605.0, [4597.0, 4595.0], symbol="XAUUSD")
    assert g["ok"], g


def test_v23_btc_open_when_gold_closed_all_name_forms():
    from datetime import datetime, timezone
    holiday = datetime(2027, 1, 1, 13, 0, tzinfo=timezone.utc)  # 1-yanvar bayram: oltin yopiq
    assert P.is_open("XAUUSD", holiday)[0] is False
    for name in ("BTCUSD", "BTCUSDT", "BTCUSDm", "ETHUSD", "btc/usd"):
        assert P.is_open(name, holiday)[0] is True, name
    assert P.is_crypto("EURUSD") is False
    assert P.is_crypto("XAUUSD") is False


def test_v24_plain_pip_signal_is_not_a_result_post():
    src = open("app/services/channel_inbox.py", encoding="utf-8").read()
    start = src.index("_RESULT_HARD = re.compile(")
    block = src[start:src.index("_NUM81", start)]
    # oddiy "pip" so'zi (masalan "(50 pip)") natija deb hisoblanmasin
    assert "pips?\\s*\\+?" not in block
    assert "\\+\\s*\\d+\\s*(pip" in block
