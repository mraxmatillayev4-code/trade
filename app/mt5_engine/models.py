"""Ma'lumot modellari va holatlar (state machine)."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class Side(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class TradeState(str, Enum):
    """Bitim (signal) umumiy holati.

    NEW -> OPEN -> (TP1_HIT -> BE_SET ->) CLOSED
    NEW -> FAILED     : hech bir lot ochilmadi
    """
    NEW = "NEW"
    OPEN = "OPEN"
    TP1_HIT = "TP1_HIT"        # TP1 guruhining lotlari TP da yopildi, BE hali qo'yilmagan
    BE_SET = "BE_SET"          # qolgan lotlar SL kirish narxiga suruldi
    BE_SKIPPED = "BE_SKIPPED"  # TP1 guruhi SL bilan yopildi yoki BE o'chirilgan: qolgan lotlar SL o'zgarmaydi
    CLOSED = "CLOSED"          # hamma lotlar yopildi, natija yozildi
    FAILED = "FAILED"
    NEEDS_REVIEW = "NEEDS_REVIEW"  # broker bilan holat aniq emas, qo'lda tekshirish kerak


class LegState(str, Enum):
    PENDING = "PENDING"        # buyurtma yuborilishidan oldin yozildi
    OPEN = "OPEN"
    CLOSED = "CLOSED"
    FAILED = "FAILED"          # aniq rad etildi (ochilmagan)
    UNKNOWN = "UNKNOWN"        # javob noaniq, broker bilan tekshirish kerak


class Outcome(str, Enum):
    WIN = "WIN"
    BREAKEVEN = "BREAKEVEN"
    LOSS = "LOSS"


@dataclass
class SignalSpec:
    """Signal ma'lumotlari. TP lar signaldan emas, sozlamadagi pip masofasidan hisoblanadi."""
    signal_id: int
    symbol: str                # umumiy nom: "XAUUSD" (broker nomi adapterda)
    side: Side
    sl: float
    entry_hint: Optional[float] = None   # signal kirish narxi (ixtiyoriy, tekshiruv uchun)
    pip_size: float = 0.1
    max_deviation_pips: float = 15.0     # bozor narxi signaldan shu qadar uzoq bo'lsa, ochilmaydi
    display_no: int = 0                  # v8: kanal signal raqami (kartada ko'rinadi, masalan 15)


@dataclass
class GroupConfig:
    """Bir TP guruhi: nechta lot, har biri qanday hajmda, qancha pipda TP."""
    count: int = 1
    lot: float = 0.01
    pips: float = 30.0


@dataclass
class EngineConfig:
    """Sozlamalar. Ularni lot_settings dagi kalitlardan to'ldirish mumkin (from_settings)."""
    tp1: GroupConfig = field(default_factory=lambda: GroupConfig(1, 0.01, 30.0))
    tp2: GroupConfig = field(default_factory=lambda: GroupConfig(1, 0.01, 50.0))
    be_enabled: bool = True
    be_buffer_pips: float = 0.0          # BE qilinganda kirishdan necha pip ustida
    modify_max_attempts: int = 5
    missing_grace_ticks: int = 15        # tarix hali yo'q bo'lsa shuncha tick kutiladi
    comment_prefix: str = "SINO"
    comment_token: bool = True          # v6: har bitimga unikal token (eski tarix bilan adashmaslik)

    @classmethod
    def from_settings(cls, d: dict) -> "EngineConfig":
        """lot_settings.get_parts_config() natijasini qabul qiladi."""
        return cls(
            tp1=GroupConfig(int(d.get("p1_count", 1)), float(d.get("p1_lot", 0.01)), float(d.get("p1_pips", 30.0))),
            tp2=GroupConfig(int(d.get("p2_count", 1)), float(d.get("p2_lot", 0.01)), float(d.get("p2_pips", 50.0))),
            be_enabled=bool(d.get("be_enabled", True)),
        )

    def validate(self) -> None:
        for name, g in (("tp1", self.tp1), ("tp2", self.tp2)):
            if not (0 <= g.count <= 10):
                raise ValueError(f"{name}.count 0..10 bo'lishi kerak")
            if g.lot <= 0:
                raise ValueError(f"{name}.lot musbat bo'lishi kerak")
            if g.pips <= 0:
                raise ValueError(f"{name}.pips musbat bo'lishi kerak")
        if self.tp1.count + self.tp2.count < 1:
            raise ValueError("kamida 1 ta lot bo'lishi kerak")


@dataclass
class OrderResult:
    """Broker javobi (adapter normallashtiradi)."""
    ok: bool
    ticket: int = 0
    price: float = 0.0
    error: str = ""
    unknown: bool = False      # True: buyurtma yuborildimi-yo'qmi noma'lum (timeout)
    invalid_stops: bool = False  # SL/TP rad etildi (10016)


@dataclass
class PositionInfo:
    ticket: int
    symbol: str
    side: Side
    volume: float
    price_open: float
    sl: float
    tp: float
    profit: float
    comment: str


@dataclass
class ClosedInfo:
    """Yopilgan pozitsiya bo'yicha tarixiy ma'lumot."""
    ticket: int
    exit_price: float
    profit: float              # swap + commission bilan birga
    reason: str                # "TP", "SL", "MANUAL", "OTHER"
