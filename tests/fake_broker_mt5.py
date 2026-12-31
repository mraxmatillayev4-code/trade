"""Sun'iy broker: MT5 xatti-harakatini simulyatsiya qiladi (test uchun)."""
from app.mt5_engine.broker import BrokerPort  # noqa: F401  (Protocol tekshiruvi uchun)
from app.mt5_engine.models import ClosedInfo, OrderResult, PositionInfo, Side


class FakeBroker:
    def __init__(self, price=3000.0):
        self.ask = price
        self.bid = price - 0.2
        self.positions_map: dict[int, PositionInfo] = {}
        self.hist: dict[int, ClosedInfo] = {}
        self.hist_comment: dict[int, str] = {}
        self.orders: list[tuple] = []          # har bir market_order chaqiruvi (audit)
        self.plan: list[str] = []              # keyingi buyurtmalar uchun xatti-harakat
        self.modify_fail_left = 0
        self.connected = True
        self._next = 1000

    # ---- helpers for tests
    def _new_ticket(self) -> int:
        self._next += 1
        return self._next

    def tp_hit(self, ticket: int) -> None:
        p = self.positions_map.pop(ticket)
        d = 1 if p.side == Side.BUY else -1
        profit = (p.tp - p.price_open) * d * p.volume * 100
        self.hist[ticket] = ClosedInfo(ticket, p.tp, profit, "TP")
        self.hist_comment[ticket] = p.comment

    def sl_hit(self, ticket: int) -> None:
        p = self.positions_map.pop(ticket)
        d = 1 if p.side == Side.BUY else -1
        profit = (p.sl - p.price_open) * d * p.volume * 100
        self.hist[ticket] = ClosedInfo(ticket, p.sl, profit, "SL")
        self.hist_comment[ticket] = p.comment

    # ---- BrokerPort
    async def market_order(self, symbol, side, volume, sl, tp, comment) -> OrderResult:
        mode = self.plan.pop(0) if self.plan else "ok"
        self.orders.append((symbol, side, volume, sl, tp, comment, mode))
        if mode == "timeout_executed":          # server bajardi, javob kelmadi
            self._open(symbol, side, volume, sl, tp, comment)
            return OrderResult(ok=False, unknown=True, error="timeout")
        if mode == "timeout_not_executed":
            return OrderResult(ok=False, unknown=True, error="timeout")
        if mode == "invalid_stops" and (sl or tp):
            return OrderResult(ok=False, invalid_stops=True, error="10016")
        if mode == "rejected":
            return OrderResult(ok=False, error="retcode=10019 no money")
        t = self._open(symbol, side, volume, sl, tp, comment)
        return OrderResult(ok=True, ticket=t, price=self.ask if side == Side.BUY else self.bid)

    def _open(self, symbol, side, volume, sl, tp, comment) -> int:
        t = self._new_ticket()
        px = self.ask if side == Side.BUY else self.bid
        self.positions_map[t] = PositionInfo(t, symbol, side, volume, px, sl, tp, 0.0, comment)
        return t

    async def positions(self):
        if not self.connected:
            return None
        return {k: v for k, v in self.positions_map.items()}

    async def find_by_comment(self, comment):
        for p in self.positions_map.values():
            if p.comment == comment:
                return p
        for t, c in self.hist_comment.items():
            if c == comment:
                return self.hist[t]
        return None

    async def modify_sl(self, symbol, ticket, sl, tp) -> OrderResult:
        if self.modify_fail_left > 0:
            self.modify_fail_left -= 1
            return OrderResult(ok=False, error="retcode=10025")
        if ticket not in self.positions_map:
            return OrderResult(ok=False, error="not found")
        p = self.positions_map[ticket]
        p.sl, p.tp = sl, tp
        return OrderResult(ok=True)

    async def close(self, symbol, ticket, volume, side) -> OrderResult:
        if ticket not in self.positions_map:
            return OrderResult(ok=False, error="not found")
        p = self.positions_map.pop(ticket)
        d = 1 if p.side == Side.BUY else -1
        exit_px = self.bid if p.side == Side.BUY else self.ask
        self.hist[ticket] = ClosedInfo(ticket, exit_px, (exit_px - p.price_open) * d * p.volume * 100, "MANUAL")
        self.hist_comment[ticket] = p.comment
        return OrderResult(ok=True)

    async def closed_info(self, ticket):
        return self.hist.get(ticket)

    async def price(self, symbol, side):
        return self.ask if side == Side.BUY else self.bid
