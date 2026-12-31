"""Adapter smoke test: ExnessDirectBridge ga o'xshash soxta bridge bilan engine oqimi."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.mt5_engine import EngineConfig, Side, SignalSpec, Store, TradeEngine  # noqa: E402
from app.services.mt5_engine_adapter import ExnessBridgeBroker  # noqa: E402


class FakeBridge:
    def __init__(self):
        self.pos = {}
        self.deals = []
        self.n = 100
        self.ask = 3000.0
        self.bid = 2999.8

    async def get_price(self, symbol):
        return {"ask": self.ask, "bid": self.bid, "price": self.ask}

    async def open_market(self, symbol, side, lot, sl=0.0, tp=0.0, comment=""):
        self.n += 1
        self.pos[self.n] = {"ticket": self.n, "symbol": symbol, "type": side, "lot": lot,
                            "price": self.ask, "sl": sl, "tp": tp, "profit": 0.0, "comment": comment}
        return {"ok": True, "ticket": self.n, "price": self.ask}

    async def positions(self):
        return [dict(p) for p in self.pos.values()]

    async def modify_sl(self, symbol, comment="", lot=0.0, sl=0.0, ticket=0, tp=0.0):
        self.pos[ticket]["sl"] = sl
        if tp:
            self.pos[ticket]["tp"] = tp
        return {"ok": True}

    async def close_position(self, ticket, symbol, pos_type, lot=None):
        p = self.pos.pop(ticket)
        self.deals.append({"position_id": ticket, "entry": "IN", "profit": 0.0, "price": p["price"],
                           "symbol": symbol, "comment": p["comment"]})
        self.deals.append({"position_id": ticket, "entry": "OUT", "profit": 5.0, "price": self.bid,
                           "symbol": symbol, "reason": "CLIENT"})
        return {"ok": True}

    async def history_deals(self, limit=10):
        return list(self.deals)


def test_adapter_flow_open_be_close():
    async def scenario():
        b = FakeBridge()
        store = Store(":memory:")
        e = TradeEngine(ExnessBridgeBroker(b), store, EngineConfig())
        sig = SignalSpec(signal_id=7, symbol="XAUUSD", side=Side.BUY, sl=2990.0,
                         entry_hint=3000.0, pip_size=0.1)
        r = await e.open_signal(sig)
        assert r["ok"], r
        assert len(b.pos) == 2
        tp_vals = sorted(round(p["tp"], 2) for p in b.pos.values())
        assert tp_vals == [3003.0, 3005.0]
        # TP1 guruhi TP da yopildi (sabab TP) -> BE
        first = min(b.pos)
        b.pos.pop(first)
        b.deals.append({"position_id": first, "entry": "OUT", "profit": 3.0, "price": 3003.0,
                        "symbol": "XAUUSD", "reason": "TP"})
        await e.tick()
        assert store.get_trade(7)["state"] == "BE_SET"
        second = max(b.pos)
        assert b.pos[second]["sl"] == store.get_trade(7)["entry"]
        # yakuniy yopilish
        b.pos.pop(second)
        b.deals.append({"position_id": second, "entry": "OUT", "profit": 4.0, "price": 3005.0,
                        "symbol": "XAUUSD", "reason": "TP"})
        await e.tick()
        t = store.get_trade(7)
        assert t["state"] == "CLOSED" and t["outcome"] == "WIN"
        # takroriy ochish yo'q
        assert (await e.open_signal(sig))["reason"] == "duplicate"
        assert len(b.pos) == 0

    asyncio.run(scenario())


def test_engine_price_fail_notifies_mt5_ochilmadi():
    import asyncio
    from app.mt5_engine import EngineConfig, Store, TradeEngine, Side, SignalSpec
    from tests.fake_broker_mt5 import FakeBroker
    msgs = []

    async def notify(t):
        msgs.append(t)

    class NoPrice(FakeBroker):
        async def price(self, symbol, side):
            return None

    import tempfile, os
    store = Store(os.path.join(tempfile.mkdtemp(), "t.db"))
    eng = TradeEngine(NoPrice(), store, EngineConfig(), notify=notify)
    spec = SignalSpec(signal_id=901, symbol="XAUUSD", side=Side.BUY, sl=3566.0,
                      entry_hint=3570.0, pip_size=0.1, max_deviation_pips=15.0)
    res = asyncio.run(eng.open_signal(spec))
    assert res["ok"] is False
    assert any("MT5 OCHILMADI" in m for m in msgs), msgs
    assert not any("BAJARILDI" in m for m in msgs)


def test_mark_failed_is_method_of_exness_trader():
    # AST tekshiruvi: import qilmasdan (sqlalchemy kerak emas) mark_failed klass ichida ekanini tasdiqlaydi
    import ast
    path = os.path.join(os.path.dirname(__file__), "..", "app", "services", "exness_trader.py")
    tree = ast.parse(open(path, encoding="utf-8").read())
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ExnessTrader")
    names = {n.name for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
    assert "mark_failed" in names
    assert not any(isinstance(n, ast.AsyncFunctionDef) and n.name == "mark_failed" for n in tree.body)
