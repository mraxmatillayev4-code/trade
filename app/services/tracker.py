"""2 lot: Lot1 +3R da yopiladi, Lot2 +4R (momentum bo'lsa +5R).

Zarar −1R (ikkala lot). Admin aytmasa ham bozor kuzatiladi.
v50: + har bir yopilishda SABAB yoziladi (TP1/TP3/TP5/SL/VAQT TUGADI/BEKOR)
     + muddat tugasa (kanal M1: 4 soat) pozitsiya bozor narxida yopiladi va
       natija kartasi yuboriladi — signal abadiy ochiq qolmaydi.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pandas as pd
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.enums import SignalStatus
from app.core.logging import get_logger
from app.database import crud
from app.database.models.signal import Signal
from app.database.models.stats import StrategyStat
from app.engine.risk import format_price, r_price

logger = get_logger(__name__)


_REASON_BY_STATUS = {
    "SL_HIT": "SL", "TP1_HIT": "BE (himoya)", "TP2_HIT": "TP2",
    "TP3_HIT": "TP3", "TP4_HIT": "TP4", "TP5_HIT": "TP5",
    "EXPIRED": "VAQT TUGADI", "CANCELLED": "BEKOR",
}


def classify_result(r: float) -> str:
    if r > 0.05:
        return "WIN"
    if r < -0.05:
        return "LOSS"
    return "BREAKEVEN"


def _momentum_ok(df: pd.DataFrame, buy: bool) -> bool:
    """v80: kuchli momentum bormi (app.engine.momentum bahosi)."""
    try:
        from app.engine import momentum
        return momentum.is_strong(df, buy)
    except Exception:  # noqa: BLE001
        return False


def _sl_reason(p) -> str:
    """v80: lot qanday yopilgani — +4R qulf bo'lsa «TP4»."""
    if int(getattr(p, "stage", 0) or 0) == 13:
        return "TP4"
    if getattr(p, "sl_moved_to_be", False):
        return "BE"
    return "SL"


def _be_sl_target(signal) -> float:
    """v125 (USER QOIDASI): TP1 tekkanda Lot2 ning yangi stopi — <b>TP1</b>
    (ilgari BE = kirish narxi edi; user "TP1 ga ko'chirilishi kerak" dedi).
    Xavfsizlik: TP1 yo'q/noto'g'ri bo'lsa — kirish narxi (BE) qaytariladi."""
    entry = float(getattr(signal, "entry", 0.0) or 0.0)
    tp1 = 0.0
    try:
        from app.engine.risk import norm_safe_targets as _NST125
        tp1 = float(_NST125(signal)[0] or 0.0)
    except Exception:  # noqa: BLE001
        tp1 = float(getattr(signal, "tp1", 0.0) or 0.0)
    if tp1 <= 0 or entry <= 0:
        return entry
    d = str(getattr(signal, "direction", "") or "").upper()
    # BUY: TP1 kirishdan YUQORI bo'lishi; SELL: PAST bo'lishi kerak.
    if (d == "BUY" and tp1 > entry) or (d == "SELL" and tp1 < entry):
        return tp1
    return entry


def _is_runner(p) -> bool:
    return int(getattr(p, "stage", 0) or 0) >= 10


def _get_admin_uid(positions=None) -> int | None:
    """v138: Telegram bildirishnomalarida boshqa test/user hisoblarini aralashtirmaslik."""
    try:
        from app.core.config import get_settings
        stg = get_settings()
        for a in (stg.admin_id_list or []):
            if str(a).isdigit() and int(a) > 0:
                return int(a)
    except Exception:
        pass
    if positions:
        try:
            return int(positions[0].user_id)
        except Exception:
            pass
    return None


class SignalTracker:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        # v81: signal bo'yicha oxirgi tekshirilgan sham vaqti — o'tkazib
        # yuborilgan shamlarni ham hisobga olish uchun (xatolik manbai edi).
        self._last_bar: dict[int, object] = {}
        # v81: jonli (tick) tekshiruvlar soni — diagnostika uchun
        self.live_checks = 0
        # v131: parallel coroutinlar (fast_tick, watchdog, pipeline) poygasining
        # va xabarlar dublikat bo'lishining oldini oluvchi lock va finish kesh
        self._signal_locks: dict[int, asyncio.Lock] = {}
        self._finished_signals: set[int] = set()
        # v132: kutish rejimida narx foyda tomonga qancha yurganini eslab qolish
        self._waiting_runaway: dict[int, float] = {}
        # v143: Exness'da haqiqatda ochilgan pozitsiyalar kesh (poyga xatosini oldini oladi)
        self._seen_exness_open: set[int] = set()
        # v182: Exness bo'sh pozitsiya soni hisoblagichi (aloqadagi 1s glitch tufayli soxta yopilishni bartaraf etish)
        self._exness_empty_ticks: dict[int, int] = {}
        # v207: Exness ochiq pozitsiyalar soni va Lot 1 bildirishnomasi
        self._exness_pos_count: dict[int, int] = {}
        self._exness_lot1_notified: set[int] = set()

    def _lock_for(self, signal_id: int) -> asyncio.Lock:
        sid = int(signal_id)
        if sid not in self._signal_locks:
            self._signal_locks[sid] = asyncio.Lock()
        return self._signal_locks[sid]

    def _bars_to_check(self, signal, df: pd.DataFrame) -> list[int]:
        """Oxirgi tekshiruvdan keyingi yopiq shamlarning POZITSIYALARI.

        v81: bot qayta ishga tushsa yoki sham oqimi uzilsa, o'tkazib
        yuborilgan shamlardagi SL/TP ham hisobga olinadi (ilgari yo'qolardi).
        """
        try:
            n = len(df)
            if n == 0:
                return []
            if "open_time" not in df.columns:
                return [n - 1]
            last_seen = self._last_bar.get(int(signal.id))
            if last_seen is None:
                return [n - 1]
            pos = []
            for i in range(n):
                try:
                    if df.iloc[i]["open_time"] > last_seen:
                        pos.append(i)
                except Exception:  # noqa: BLE001
                    continue
            if not pos:
                return []
            return pos[-240:]     # cheksiz catch-up bo'lmasin
        except Exception:  # noqa: BLE001
            return [len(df) - 1]

    def _mark_bar(self, signal, df: pd.DataFrame) -> None:
        try:
            if "open_time" in df.columns and len(df):
                self._last_bar[int(signal.id)] = df.iloc[-1]["open_time"]
                if len(self._last_bar) > 800:
                    self._last_bar.clear()
        except Exception:  # noqa: BLE001
            pass

    async def update_for_candle(self, session: AsyncSession, signal: Signal,
                                df: pd.DataFrame, notifier=None) -> None:
        """Yopiq sham(lar) bo'yicha kuzatish — v81: o'tkazib yuborilgan
        shamlarni ham tartib bilan tekshiradi (SL/TP o'tib ketmaydi)."""
        sid = int(getattr(signal, "id", 0) or 0)
        if sid and sid in self._finished_signals:
            return
        if not bool(getattr(signal, "is_active", True)):
            return
        async with self._lock_for(sid):
            if sid and sid in self._finished_signals:
                return
            if not bool(getattr(signal, "is_active", True)):
                return
            try:
                pos = self._bars_to_check(signal, df)
                if not pos:
                    return
                for i in pos:
                    # momentum uchun oldingi shamlar ham beriladi (v80 qoidasi),
                    # SL/TP tekshiruvi esa AYNAN shu shamning high/low bo'yicha.
                    win = df.iloc[max(0, i - 40): i + 1]
                    await self._process(session, signal, win, notifier)
                    try:
                        await session.refresh(signal)
                    except Exception:  # noqa: BLE001
                        pass
                    if not bool(getattr(signal, "is_active", True)):
                        break
                self._mark_bar(signal, df)
            except Exception as exc:  # noqa: BLE001
                logger.exception("Tracker xatosi signal #%s: %s", signal.id, exc)

    async def live_tick(self, session: AsyncSession, signal: Signal, price: float,
                        df: pd.DataFrame | None = None, notifier=None) -> bool:
        """v81: JONLI narx bo'yicha tekshiruv (sham yopilishini kutmaysiz).

        Narx SL yoki TP darajasidan o'tsa — shu yerda yopiladi (broker kabi).
        Momentum qarori uchun yaqin shamlardan foydalanadi.
        """
        sid = int(getattr(signal, "id", 0) or 0)
        if sid and sid in self._finished_signals:
            return False
        if not bool(getattr(signal, "is_active", True)):
            return False
        try:
            px = float(price or 0)
            if px <= 0:
                return False
            async with self._lock_for(sid):
                if sid and sid in self._finished_signals:
                    return False
                if not bool(getattr(signal, "is_active", True)):
                    return False
                base = None
                if df is not None and len(df):
                    base = df.tail(30).copy()
                if base is None or len(base) == 0:
                    import pandas as _pd
                    base = _pd.DataFrame(
                        [{"open": px, "high": px, "low": px, "close": px, "volume": 0.0}]
                    )
                else:
                    r = base.iloc[-1].to_dict()
                    r["high"] = max(float(r.get("high", px)), px)
                    r["low"] = min(float(r.get("low", px)), px)
                    r["close"] = px
                    base.iloc[-1] = r
                self.live_checks += 1
                await self._process(session, signal, base, notifier)
                return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("[TRACKER] jonli tekshiruv #%s: %s",
                           getattr(signal, "id", "?"), exc)
            return False

    # ================= v84: KIRISH NUQTASI (kutish / bekor) =================
    async def entry_tick(self, session: AsyncSession, signal: Signal, price: float,
                         notifier=None) -> str:
        """Kutayotgan signalni tekshiradi: narx zonaga keldi → ochadi,
        muddat tugadi → BEKOR qiladi (savdo ochilmaydi).

        Qaytaradi: "filled" | "expired" | "wait" | "skip"
        """
        from app.engine import entry as EN
        from app.services import entry_settings as ES
        if not EN.is_waiting(signal):
            return "skip"
        px = float(price or 0)
        # muddat tugagan bo'lsa narx bor-yo'qligidan qat'i nazar BEKOR qilamiz
        _exp = getattr(signal, "entry_expires_at", None)
        if _exp is None:
            try:
                vals0 = await ES.load(session)
                _exp = EN.deadline(int(vals0.get(ES.K_WAIT, 60) or 60),
                                   now=(getattr(signal, "created_at", None)
                                        or datetime.now(timezone.utc)))
            except Exception:  # noqa: BLE001
                _exp = None
        if EN.expired(_exp) and px <= 0:
            _expired_now = True
        else:
            _expired_now = False
        d = str(signal.direction or "")
        buy = d.upper() == "BUY"
        lo = float(signal.entry_low or 0)
        hi = float(signal.entry_high or 0)

        # v132: HARAKAT O'TIB KETGANDA TUZOQDAN HIMOYASI (RUNAWAY INVALIDATION)
        # Agar narx kirmasdan oldin maqsad tomonga 30+ pip yurib qo'ysa va keyin
        # zonaga qaytsa — bu yangi kirish emas, impuls so'nib qulayotgan bozor!
        # Bunday holatda signal bekor qilinadi, qaytishda kirmaymiz.
        from app.engine.sizing import pip_size as _pip_size132
        _pip132 = _pip_size132(signal.symbol)
        _run_thresh = 30.0 * _pip132   # Oltinda 30 pip = 3.0$
        
        sid = int(signal.id)
        if buy and px > hi:
            _cur_run = px - hi
            _old_run = self._waiting_runaway.get(sid, 0.0)
            if _cur_run > _old_run:
                self._waiting_runaway[sid] = _cur_run
        elif (not buy) and px < lo and px > 0:
            _cur_run = lo - px
            _old_run = self._waiting_runaway.get(sid, 0.0)
            if _cur_run > _old_run:
                self._waiting_runaway[sid] = _cur_run

        _max_run = self._waiting_runaway.get(sid, 0.0)
        if _max_run >= _run_thresh:
            self._waiting_runaway.pop(sid, None)
            signal.entry_status = "CANCELLED"
            signal.status = SignalStatus.CANCELLED.value
            signal.is_active = False
            _run_pips = _max_run / _pip132
            signal.close_reason = f"BEKOR: narx kirmasdan +{_run_pips:.0f} pip yurib ketdi"
            signal.closed_at = datetime.now(timezone.utc)
            await session.commit()
            logger.info("[TRACKER] #%s RUNAWAY BEKOR: kirmasdan +%.0f pip yurgan", signal.id, _run_pips)
            if notifier:
                try:
                    no = f"№{signal.signal_no} " if getattr(signal, "signal_no", None) else ""
                    _bd = "BUY" if buy else "SELL"
                    await notifier.send_event(
                        f"⚠️ <b>{no}{signal.symbol} {_bd}</b> — <b>kirish BEKOR qilindi</b>:\n"
                        f"   Narx zonaga kirmasdan oldin maqsadga qarab <b>+{_run_pips:.0f} pip</b> yurib bo'ldi.\n"
                        f"   Harakat o'tib ketgani sababli qaytishda kirmaymiz (tuzoqdan himoya)."
                    )
                except Exception as _exc_run:  # noqa: BLE001
                    logger.warning("[TRACKER] runaway bekor xabari: %s", _exc_run)
            return "expired"

        # v122: "qaytish rejimi" (SIGNAL_UND) — narx SL tomondan zona
        # ICHIGA qaytishini kutmokda; logika teskari zona tekshiruvi bilan.
        _und122 = str(getattr(signal, "entry_mode", "") or "") == "SIGNAL_UND"
        if _und122:
            ok, fill = EN.zone_hit_reverse(d, lo, hi, px)
        else:
            ok, fill = EN.zone_hit(d, lo, hi, px)
        if not ok and _expired_now:
            ok, fill = False, 0.0
        if ok:
            self._waiting_runaway.pop(sid, None)
            fill = float(fill)
            before = float(signal.entry or 0)
            signal.entry = round(fill, 2)
            # v133: kanalning asl zonasi saqlanadi (entry_low/high o'chirilmaydi)
            if not signal.entry_low:
                signal.entry_low = lo
            if not signal.entry_high:
                signal.entry_high = hi
            
            # v209 (USER QOIDASI): Lot 1 TP (+30 pip) va Lot 2 TP (+50 pip) qat'iy alohida hisoblanadi!
            # tp2 HECH QACHON tp1 ga tenglashtirilmaydi!
            if str(getattr(signal, "entry_tps_src", "") or "").upper() != "CHANNEL":
                from app.services import lot_settings as _LS_TRK
                from app.engine.sizing import pip_size as _PSZ_TRK
                _pip_t = float(_PSZ_TRK(signal.symbol) or 0.1)
                _p_cfg_t = await _LS_TRK.get_parts_config(session, None)
                _p1_pips_t = float(_p_cfg_t.get("p1_pips", 30.0) or 30.0)
                _p2_pips_t = float(_p_cfg_t.get("p2_pips", 50.0) or 50.0)
                if buy:
                    signal.tp1 = round(fill + _p1_pips_t * _pip_t, 2 if fill > 500 else 5)
                    signal.tp2 = round(fill + _p2_pips_t * _pip_t, 2 if fill > 500 else 5)
                else:
                    signal.tp1 = round(fill - _p1_pips_t * _pip_t, 2 if fill > 500 else 5)
                    signal.tp2 = round(fill - _p2_pips_t * _pip_t, 2 if fill > 500 else 5)
                signal.tp3 = signal.tp2

            # v128 (X9): izohni AVVAL qisqartirib, keyin "· kirdi N" qo'shamiz —
            # eski holatda qator oxiridan kesilib "kirdi 4,)" ko'rinishi chiqardi.
            _b128 = str(signal.entry_note or "")[:72].rstrip()
            signal.entry_note = (f"{_b128} · kirdi {fill:,.2f}").strip()[:96]
            _old_note_line = None
            # v99: zona fill dan keyin darajalarni YANGI kirishga tekshiramiz
            from app.engine.sizing import resanitize_levels as _RS99
            _rs = _RS99(d, float(signal.entry), signal.sl, signal.tp1,
                        signal.tp2, signal.tp3, signal.entry_tps_src,
                        signal.symbol)
            if not _rs["ok"]:
                signal.entry_status = "CANCELLED"
                signal.status = SignalStatus.CANCELLED.value
                signal.is_active = False
                signal.close_reason = ("RAD: " + _rs["why"])[:96]
                signal.closed_at = datetime.now(timezone.utc)
                await session.commit()
                logger.warning("[TRACKER] #%s v99 RAD (zona fill): %s",
                               signal.id, _rs["why"])
                # v124 (USER): RAD bekor ham JIM O'TMAYDI — karta "KUTILMOQDA"
                # deb sobit qolmasligi uchun aniq xabar yuboramiz.
                if notifier:
                    try:
                        _bd = "BUY" if buy else "SELL"
                        await notifier.send_event(
                            f"\u274C <b>№{signal.id} {signal.symbol} {_bd}</b> — "
                            f"kirish BEKOR qilindi:\n"
                            f"   {_rs['why'][:70]}\n"
                            f"   (narx zona dan o'tib ketgan / SL teskari bo'lib "
                            f"qolgan — quvish yo'q)")
                    except Exception as _exc_r:  # noqa: BLE001
                        logger.warning("[TRACKER] #%s RAD bekor xabari: %s",
                                       signal.id, _exc_r)
                return "cancelled"
            signal.sl = float(_rs["sl"])
            signal.tp1 = float(_rs["tp1"])
            signal.tp2 = float(_rs["tp2"])
            signal.tp3 = float(_rs["tp3"])
            signal.entry_tps_src = _rs["tps_src"]
            signal.entry_status = "FILLED"
            # v128 (X9): "· kirdi N" yuqorida yozilgan (fill BUTUN ko'rinadi,
            # sinmaydi) — bu yerda qayta qo'shilmaydi.
            # v109: TP lar resanitize'da AQlli qayta hisoblandi (R345 → 3R/4R/5R,
            # kanal TP lari saqlanadi). R345 da tps_extra ham yangilanadi.
            try:
                if str(getattr(signal, "entry_tps_src", "") or "") == "R345":
                    import json as _j109
                    signal.tps_extra = _j109.dumps(
                        [float(signal.tp1), float(signal.tp2), float(signal.tp3)])
            except Exception:  # noqa: BLE001
                pass
            await session.commit()
            logger.info("[TRACKER] #%s KIRDI %.2f (reja %.2f)", signal.id, fill, before)
            # v234: MT5 Exness to'g'ridan-to'g'ri ijrosi (KIRDI holatida zudlik bilan ochish)
            try:
                from app.services.exness_trader import ExnessTrader
                if await ExnessTrader.is_exness_active(session):
                    ex_res = await ExnessTrader.execute_signal(session, signal, notifier=notifier)
                    logger.info("[TRACKER] ExnessTrader KIRDI ijrosi (#%s): %s", signal.id, ex_res)
                    if not ex_res.get("ok") and not ex_res.get("already_executed"):
                        await ExnessTrader.mark_failed(session, signal, ex_res.get("reason") or "xato")
            except Exception as exc:  # noqa: BLE001
                logger.error("[TRACKER] kirishda ochish: %s", exc)
            if notifier:
                try:
                    _d = "BUY" if buy else "SELL"
                    from app.engine.risk import last_tp_of_signal as _LTB
                    _ltb = float(_LTB(signal) or signal.tp1 or 0)
                    # v128 (X6): KUTILGAN VAQT = HAQIQIY o'tgan vaqt (sozlama
                    # emas). Oldin "Oxirgi TP ... (60 daq kutildi)" deb
                    # SOZLAMADAGI maksimum ko'rsatar, narx 40 daqiqada kirsa
                    # ham yolg'on "60" chiqardi.
                    _pct = float(ES.cached().get(ES.K_WAIT, 60))
                    try:
                        _c128 = signal.created_at
                        if _c128 and getattr(_c128, "tzinfo", None) is None:
                            _c128 = _c128.replace(tzinfo=timezone.utc)
                        _w128 = max(0, int(((datetime.now(timezone.utc) - _c128).total_seconds()) / 60)) if _c128 else int(_pct)
                    except Exception:  # noqa: BLE001
                        _w128 = int(_pct)
                    import html as _html
                    _note_raw = str(signal.entry_note or "").strip()
                    if _note_raw.startswith("(") and _note_raw.endswith(")"):
                        _note_raw = _note_raw[1:-1].strip()
                    _note_esc = _html.escape(_note_raw, quote=False)
                    await notifier.send_event(
                        f"\u2705 <b>KIRDI: {signal.symbol} {_d}</b> @ "
                        f"<b>{format_price(signal.entry)}</b>\n"
                        f"   Zona: {format_price(lo)} \u2013 {format_price(hi)} "
                        f"({_note_esc})\n"
                        f"   \U0001F6D1 Stop {format_price(signal.sl)} \u00B7 "
                        f"Oxirgi TP {format_price(_ltb)} "
                        f"(\u23F1 haqiqiy {_w128} daq kutildi)")
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[TRACKER] kirish xabari: %s", exc)
            return "filled"
        # narx hali kelmadi — muddatni tekshiramiz
        if px <= 0 and not _expired_now:
            return "wait"
        if _expired_now or EN.expired(_exp):
            try:
                vals = await ES.load(session)
                wait_min = int(vals.get(ES.K_WAIT, 60) or 60)
            except Exception:  # noqa: BLE001
                wait_min = 60
            # v126: NOW+zona signali kun oxirigacha kutgan bo'ladi — bekor
            # xabaridagi muddat matni haqiqiy kutilish muddatini aytishi kerak.
            _v126dayend = False
            try:
                _e126 = getattr(signal, "entry_expires_at", None)
                _c126 = getattr(signal, "created_at", None)
                if _e126 is not None and _c126 is not None:
                    if getattr(_c126, "tzinfo", None) is None:
                        _c126 = _c126.replace(tzinfo=timezone.utc)
                    _span126 = _e126 - _c126
                    _v126dayend = (_span126 > timedelta(minutes=wait_min + 5))
            except Exception:  # noqa: BLE001
                _v126dayend = False
            signal.entry_status = "CANCELLED"
            signal.status = SignalStatus.CANCELLED.value
            signal.is_active = False
            signal.close_reason = EN.CANCEL_TEXT
            signal.closed_at = datetime.now(timezone.utc)
            if not signal.entry_skip:
                if _und122 or _v126dayend:
                    signal.entry_skip = ("kun oxiri — zona qaytmadi "
                                         f"({lo:,.2f}-{hi:,.2f}) "
                                         f"({('v122' if _und122 else 'v126')})")[:160]
                else:
                    signal.entry_skip = (f"narx {wait_min} daqiqada zonaga "
                                         f"kelmadi ({lo:,.2f}-{hi:,.2f})")[:160]
            await session.commit()
            logger.info("[TRACKER] #%s KIRISH BO'LMADI (muddat %s daq)", signal.id, wait_min)
            # v124 (USER): karta chiqarilgan WAIT signalining bekor qilinishi
            # JIM O'TMAS. v94 "karta yuborilmaydi" qoidasi faqat foydalanuvchi
            # HECH KO'RMAGAN bekorlar uchun edi; karta ko'rsatilgan signal
            # eski kartani sobit "KUTILMOQDA" holatida qoldirib yo'q bo'lardi.
            if notifier:
                try:
                    _bd = "BUY" if buy else "SELL"
                    if _und122 or _v126dayend:
                        _mud = ("Toshkent kuni oxiri "
                                f"({('v122 qaytish' if _und122 else 'v126 NOW+zona')})")
                    else:
                        _mud = f"{wait_min} daqiqa"
                    # v128 (X11): "teknik imkonsiz" yozuvi OLIB TASHLANDI —
                    # imkon bo'lsa eski karta void_card orqali o'chiriladi/belgi-
                    # lanadi; aks holda qisqa bekor xabari (yolg'on bahonasiz)
                    # yuboriladi.
                    try:
                        _vd = getattr(notifier, "void_card", None)
                        if callable(_vd):
                            await _vd(int(signal.id), reason="BEKOR")
                    except Exception:  # noqa: BLE001
                        pass
                    await notifier.send_event(
                        f"\u23F0 <b>№{signal.id} {signal.symbol} {_bd}</b> — "
                        f"kirish BEKOR qilindi.\n"
                        f"   {_mud} ichida narx zona "
                        f"{format_price(lo)}\u2013{format_price(hi)} ga kelmadi. "
                        f"Eski kutish kartasi endi amalda emas.")
                except Exception as _exc_b:  # noqa: BLE001
                    logger.warning("[TRACKER] #%s bekor xabari: %s", signal.id, _exc_b)
            return "expired"
        return "wait"

    def expiry_minutes(self, signal) -> int:
        try:
            return int(self._settings.expiry_minutes_for(
                str(signal.timeframe or "1m"),
                str(getattr(signal, "quality_mode", "") or ""),
            ))
        except Exception:  # noqa: BLE001
            return 240

    async def expire_signal(self, session: AsyncSession, signal: Signal,
                            price: float, notifier=None) -> bool:
        """Muddati tugagan signalni yopadi. Savdo (SL/TP) MT5 da — u bu yerda yopilmaydi."""
        try:
            signal.status = SignalStatus.EXPIRED.value
            signal.is_active = False
            signal.closed_at = datetime.now(timezone.utc)
            signal.close_reason = "MUDDAT TUGADI"
            await session.commit()
            self._finished_signals.add(int(signal.id or 0))
            logger.info("[TRACKER] #%s muddat tugadi (signal yopildi, MT5 savdosi o'zgarmaydi)", signal.id)
            if notifier:
                no = f"\u2116{signal.signal_no} " if getattr(signal, "signal_no", None) else ""
                try:
                    await notifier.send_event(
                        f"\u23F3 <b>{no}{signal.symbol}</b> \u2014 <b>muddat tugadi</b> "
                        f"({self.expiry_minutes(signal)} daqiqa)."
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[TRACKER] muddat xabari: %s", exc)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.exception("[TRACKER] expiry xatosi #%s: %s", getattr(signal, "id", "?"), exc)
            try:
                await session.rollback()
            except Exception:  # noqa: BLE001
                pass
            return False

    async def sweep_expired(self, session: AsyncSession, symbol: str | None = None,
                            notifier=None, price_lookup=None) -> int:
        """Muddati o'tgan barcha ochiq signallarni yopadi (soat mexanizmi)."""
        from app.database import crud
        closed = 0
        try:
            syms = [symbol] if symbol else None
            opens = []
            if syms:
                opens = await crud.get_active_signals(session, syms[0])
            else:
                opens = list((await session.execute(
                    select(Signal).where(Signal.is_active.is_(True))
                )).scalars().all())
            now = datetime.now(timezone.utc)
            for sig in opens:
                created = sig.created_at
                if created is None:
                    continue
                if created.tzinfo is None:
                    created = created.replace(tzinfo=timezone.utc)
                age = (now - created).total_seconds() / 60.0
                # v84: kutayotgan (WAIT) signalni muddat bo'yicha entry_tick yopadi
                try:
                    from app.engine import entry as _EN5
                    if _EN5.is_waiting(sig):
                        continue
                except Exception:  # noqa: BLE001
                    pass
                if age < self.expiry_minutes(sig):
                    continue
                price = None
                if price_lookup is not None:
                    try:
                        price = await price_lookup(sig.symbol)
                    except Exception:  # noqa: BLE001
                        price = None
                if not price:
                    price = float(sig.close_price or sig.entry or 0.0) or None
                if not price:
                    continue
                if await self.expire_signal(session, sig, float(price), notifier):
                    closed += 1
        except Exception as exc:  # noqa: BLE001
            logger.exception("[TRACKER] sweep xatosi: %s", exc)
        return closed

    async def _process(self, session: AsyncSession, signal: Signal,
                       df: pd.DataFrame, notifier) -> None:
        sid = int(getattr(signal, "id", 0) or 0)
        if sid and sid in self._finished_signals:
            return
        if not bool(getattr(signal, "is_active", True)):
            return
        if df is None or len(df) < 1:
            return
        last = df.iloc[-1]
        high = float(last["high"])
        low = float(last["low"])
        buy = str(signal.direction).upper() == "BUY"
        positions: list = []  # virtual pozitsiyalar olib tashlangan; savdo MT5 da

        # v99: DARAJALAR HIMOYASI — SL kirishning teskari tomonida bo'lsa
        # (eski/nosog'lom signal), pozitsiyalarni kirish narxida yopamiz
        # (0 R, hisob ifloslanmaydi) va signalni BEKOR qilamiz.
        try:
            from app.engine.sizing import levels_side_ok as _LSO99
            if not _LSO99(signal.direction, signal.entry, signal.sl):
                signal.status = SignalStatus.CANCELLED.value
                signal.is_active = False
                signal.close_reason = "RAD: darajalar (v99)"
                signal.closed_at = datetime.now(timezone.utc)
                await session.commit()
                logger.warning("[TRACKER] #%s v99 RAD (tick): SL teskari "
                               "tomonda (entry=%.2f sl=%.2f)", signal.id,
                               float(signal.entry or 0), float(signal.sl or 0))
                return
        except Exception as exc:  # noqa: BLE001
            logger.warning("[TRACKER] v99 side guard: %s", exc)

        # 0) MUDDAT: kanal M1 signali belgilangan daqiqadan keyin yopiladi
        created = getattr(signal, "created_at", None)
        if created is not None:
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            age_min = (datetime.now(timezone.utc) - created).total_seconds() / 60.0
            if age_min >= self.expiry_minutes(signal):
                await self.expire_signal(session, signal, float(last["close"]), notifier)
                return

        if not positions:
            if signal.is_active:
                # paper yo'q — signalni ham yopamiz emas, kutyapmiz
                # v128 (X7): ZOMBI diagnostikasi — pozitsiyasiz faol signal
                # ("2/2 BITIM YUTDI" holati ochiq qolardi). Sabab yozib turiladi
                # (keyingi auditda shu log ko'rinadi).
                try:
                    import time as _zt
                    _zmap = globals().setdefault("_ZOMBIE_TS", {})
                    _zk = getattr(signal, "id", 0)
                    if _zt.time() - _zmap.get(_zk, 0.0) > 600:
                        _zmap[_zk] = _zt.time()
                        logger.warning(
                            "[TRACKER] #%s ZOMBI-holat: faol signal, pozitsiya YO'Q "
                            "(status=%s entry_status=%s mode=%s r=%s) — kuzatuv "
                            "davom etadi, bekor qilinmaydi",
                            getattr(signal, "id", "?"),
                            getattr(signal, "status", ""),
                            getattr(signal, "entry_status", ""),
                            getattr(signal, "entry_mode", ""),
                            getattr(signal, "r_multiple", None))
                except Exception:  # noqa: BLE001
                    pass
            return

