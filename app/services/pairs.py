# -*- coding: utf-8 -*-
"""v20: KUZATILADIGAN JUFTLIKLAR ro'yxati.

- XAUUSDT (oltin) — ASOSIY, doim birinchi, o'chirib bo'lmaydi.
- Qo'shimcha juftliklar — admin tugmasi orqali qo'shiladi/o'chiriladi, eng ko'pi MAX_EXTRA ta.
- Ro'yxat DB (system_log, component="extra_pairs") da saqlanadi — Render qayta ishga tushganda yo'qolmaydi.
- Qo'shishda juftlik haqiqatan mavjudligi tekshiriladi (tarixiy shamlar olinadi).
- Bozor vaqti: kripto (Binance, ...USDT) — doim ochiq; boshqalar — oltin jadvali (gold_schedule).
"""
from __future__ import annotations

import re
from typing import Awaitable, Callable

GOLD = "XAUUSDT"
GOLD_ALIASES = {"XAUUSD", "XAUUSDT", "XAU", "GOLD", "XAUUSDM"}
MAX_EXTRA = 5
COMPONENT = "extra_pairs"

_extra: list[str] = []
_candles = None  # CandleManager (bind() orqali)
_save_cb: Callable[[list[str]], Awaitable[None]] | None = None


def bind(candles) -> None:
    global _candles
    _candles = candles


def symbols() -> list[str]:
    """Kuzatiladigan barcha juftliklar: avval oltin, keyin qo'shimchalar."""
    return [GOLD] + list(_extra)


def extras() -> list[str]:
    return list(_extra)


def normalize(raw: str) -> str:
    s = re.sub(r"[\s/_\-]", "", (raw or "").strip().upper())
    if s and not s.endswith(("USDT", "USD")) and s not in GOLD_ALIASES and len(s) <= 6:
        s = s + "USDT"
    return s


def is_gold(sym: str) -> bool:
    s = (sym or "").upper()
    return s in GOLD_ALIASES or s.startswith("XAU") or s == GOLD


KNOWN_CRYPTO = {"BTC", "ETH", "SOL", "BNB", "XRP", "ADA", "DOGE", "LTC", "DOT", "AVAX", "LINK", "TRX", "MATIC"}


def is_crypto(sym: str) -> bool:
    """Kripto: USDT bilan tugaydi, yoki ma'lum kripto nomi (BTC, ETH...) + USD/USDT/USDm."""
    s = re.sub(r"[\s/_\-]", "", (sym or "").upper())
    if is_gold(s):
        return False
    if s.endswith("USDT"):
        return True
    for suf in ("USDM", "USD"):
        if s.endswith(suf):
            return s[: -len(suf)] in KNOWN_CRYPTO
    return False


def is_open(sym: str, now=None) -> tuple[bool, str]:
    """Juftlik bozori ochiqmi (izoh bilan)."""
    if is_crypto(sym):
        return True, "kripto — 24/7"
    from app.services import gold_schedule as _gs
    if _gs.is_open(now):
        return True, ""
    return False, _gs.gate(now)[1]


def base(sym: str) -> str:
    """Brokerdagi nomdan asosiy juftlik: BTCUSDm / BTCUSDT / BTC/USD -> BTCUSD; oltin -> XAUUSD."""
    s = re.sub(r"[\s/_\-]", "", (sym or "").upper())
    if not s:
        return ""
    if is_gold(s):
        return "XAUUSD"
    i = s.find("USD")
    return s[:i + 3] if i > 0 else s


def same_symbol(a: str, b: str) -> bool:
    ba, bb = base(a), base(b)
    return bool(ba) and ba == bb


# 1 pip narxi (oltin 0.1). Qo'shimcha kriptolar uchun taxminiy qiymat — sozlash kerak (3-bosqich).
PIP_SIZES = {"BTC": 1.0, "ETH": 0.1}


def pip_size(sym: str) -> float:
    if is_gold(sym):
        return 0.1
    b = base(sym)
    coin = b[:-3] if b.endswith("USD") else b
    if coin in PIP_SIZES:
        return PIP_SIZES[coin]
    return 0.01 if is_crypto(sym) else 0.0001


def is_tradable(sym: str) -> bool:
    """Savdo (signal/MT5) shu juftlik uchun ruxsat etilganmi: oltin yoki ro'yxatdagi qo'shimcha."""
    if is_gold(sym):
        return True
    b = base(sym)
    return any(base(x) == b for x in _extra)


def _validate_sym_format(sym: str) -> str | None:
    if not sym:
        return "Juftlik nomi bo'sh."
    if is_gold(sym):
        return "Bu asosiy oltin juftligi — u allaqachon kuzatilmoqda."
    if not re.fullmatch(r"[A-Z0-9]{3,20}", sym):
        return "Noto'g'ri nom. Masalan: BTCUSDT yoki ETHUSDT."
    return None


async def _exists_on_market(sym: str) -> bool:
    if _candles is None:
        return False
    try:
        df = await _candles._rest_for(sym).get_klines(sym, "1m", 5)
        return df is not None and len(df) > 0
    except Exception:  # noqa: BLE001
        return False


async def add(raw: str) -> tuple[bool, str]:
    sym = normalize(raw)
    err = _validate_sym_format(sym)
    if err:
        return False, err
    if sym in _extra:
        return False, f"{sym} allaqachon ro'yxatda."
    if len(_extra) >= MAX_EXTRA:
        return False, f"Eng ko'pi {MAX_EXTRA} ta qo'shimcha juftlik qo'shish mumkin. Avval bittasini o'chiring."
    if not await _exists_on_market(sym):
        return False, f"{sym} topilmadi yoki ma'lumot olinmadi. Nomini tekshirib qayta yozing."
    _extra.append(sym)
    if _candles is not None:
        try:
            await _candles.load_symbol(sym)
        except Exception:  # noqa: BLE001
            pass
    await _persist()
    return True, f"{sym} qo'shildi. Bot endi uni kuzatadi."


async def remove(raw: str) -> tuple[bool, str]:
    sym = normalize(raw)
    if is_gold(sym) or sym == GOLD:
        return False, "Asosiy oltin (XAUUSD) o'chirilmaydi."
    if sym not in _extra:
        return False, f"{sym} ro'yxatda yo'q."
    _extra.remove(sym)
    await _persist()
    return True, f"{sym} o'chirildi."


async def _persist() -> None:
    if _save_cb is not None:
        try:
            await _save_cb(list(_extra))
        except Exception:  # noqa: BLE001
            pass


async def load(session) -> None:
    """Startup'da DB dan qo'shimcha juftliklarni o'qiydi."""
    global _save_cb
    from app.services.channel_store import load_json_log, save_json_log

    async def _save(lst: list[str]) -> None:
        from app.database.session import async_session_factory
        async with async_session_factory() as s:
            await save_json_log(s, COMPONENT, {"symbols": lst})

    _save_cb = _save
    data = await load_json_log(session, COMPONENT)
    clean: list[str] = []
    for s in (data.get("symbols") or []):
        n = normalize(str(s))
        if n and not is_gold(n) and n not in clean and len(clean) < MAX_EXTRA:
            clean.append(n)
    _extra[:] = clean
