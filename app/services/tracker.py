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
from app.paper_trading.engine import PaperEngine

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
    def __init__(self, paper_engine: PaperEngine, settings: Settings) -> None:
        self._paper = paper_engine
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
            n_open = 0
            try:
                from app.services.exness_trader import ExnessTrader
                if await ExnessTrader.is_exness_active(session):
                    ex_res = await ExnessTrader.execute_signal(session, signal, notifier=notifier)
                    logger.info("[TRACKER] ExnessTrader KIRDI ijrosi (#%s): %s", signal.id, ex_res)
                    if not ex_res.get("ok") and not ex_res.get("already_executed"):
                        await ExnessTrader.mark_failed(session, signal, ex_res.get("reason") or "xato")
                else:
                    from app.services.channel_inbox import _users_for_signal
                    users = await _users_for_signal(session, self._settings)
                    n_open = await self._paper.open_for_signal(session, signal, users)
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

    async def _fill(self, session, pos, price: float, *,
                    count_trade: bool = True, reason: str = "") -> None:
        await self._paper.apply_fill(
            session, pos, price, portion=0.0, is_final=True,
            exit_price_for_remaining=price, count_trade=count_trade, reason=reason,
        )
        # v125: REAL brokerda ham yopish — natarj (SL/TP/TP1/TP2) sabablarini
        # broker o'zi bajaradi (SL/TP ochishda yozilgan); faqat "VAQT TUGADI /
        # RAD / BEKOR" kabi vaqt/xato yopilishlarini biz yuboramiz.
        # (Ilgari bu umuman yo'q edi — real pozitsiya oxirgacha qolib ketardi!)
        try:
            _r = str(reason or "")
            native = _r[:4] in ("TP1_", "TP2_") or _r in ("SL", "BE", "TP4")
            if _r and not native:
                from app.services import broker as _brkf
                _cfgf = await _brkf.load_cfg(session)
                if _brkf.is_ready(_cfgf) and _brkf.owner_id(_cfgf) == int(pos.user_id or 0):
                    _tagf = "Lot1" if int(getattr(pos, "stage", 0) or 0) < 10 else "Lot2"
                    await _brkf.enqueue(
                        session, "CLOSE", symbol=pos.symbol, side=pos.direction,
                        lot=round(float(pos.qty_total or 0) / 100.0, 2),
                        signal_id=int(getattr(pos, "signal_id", 0) or 0),
                        price=float(price or 0.0), comment="SINO " + _tagf)
                    logger.info("[BRK] auto-yopish navbatga #%s %s", pos.signal_id, _tagf)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[BRK] auto-yopish enqueue: %s", exc)

    @staticmethod
    def _px(bar, level: float, buy: bool, kind: str) -> float:
        """v81: GAP himoyasi.

        Sham darajadan nariga ochilib ketgan bo'lsa, buyurtma darajada emas,
        shamning OCHILISH narxida bajariladi (real brokerdagidek).
        """
        try:
            op = float(bar["open"])
        except Exception:  # noqa: BLE001
            return float(level)
        lv = float(level)
        # v82: TP — LIMIT buyurtma: har doim AYNAN TP narxida bajariladi
        # (narx nariga sakrasa ham ortiqcha foyda yozilmaydi — brokerdagidek).
        # SL — bozor buyurtmasi: gap bo'lsa ochilish narxida (zarar ko'proq).
        if kind == "sl":
            if buy and op < lv:
                return op
            if (not buy) and op > lv:
                return op
        return lv

    # ---------- Muddat (M1 signallar abadiy ochiq qolmasin) ----------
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
        """Muddati tugagan signalni bozor narxida yopadi + natija kartasi."""
        try:
            # v11: Exness MT5 faol bo'lsa, savdo va natija MT5 engine da — bu eski "muddat" xabari kerak emas
            from app.services.exness_trader import ExnessTrader
            if await ExnessTrader.is_exness_active(session):
                signal.status = SignalStatus.EXPIRED.value
                signal.is_active = False  # v13: qayta tekshirilmasin (log sikli tuzatildi)
                signal.closed_at = datetime.now(timezone.utc)
                signal.close_reason = "Exness egalik qiladi"
                await session.commit()
                self._finished_signals.add(int(signal.id or 0))
                logger.info("[TRACKER] #%s muddat: Exness egalik qiladi — xabar yuborilmadi", signal.id)
                return True
            positions = await self._paper.open_positions(session, signal_id=signal.id)
            for i, p in enumerate(positions):
                try:
                    await self._fill(session, p, price, count_trade=(i == 0),
                                     reason="VAQT TUGADI")
                except Exception as exc:  # noqa: BLE001
                    logger.error("[TRACKER] expiry fill: %s", exc)
            stats = await self._paper.signal_pnl(session, signal.id, mark_price=price)
            r = float(stats.get("r_avg") or 0.0)
            # muddat bo'yicha kichik natija "g'alaba" deb hisoblanmaydi (halol statistika)
            if abs(r) < 0.5:
                r = round(r, 3)
            signal.status = SignalStatus.EXPIRED.value
            await session.commit()
            if notifier:
                no = f"№{signal.signal_no} " if getattr(signal, "signal_no", None) else ""
                await notifier.send_event(
                    f"\u23F3 <b>{no}{signal.symbol}</b> — <b>muddat tugadi</b> "
                    f"({self.expiry_minutes(signal)} daqiqa). Yopilish: {format_price(price)} · "
                    f"{r:+.2f}R · {stats.get('total_pnl', 0.0):+,.2f}$"
                )
            if abs(r) < 0.5:
                signal.status = SignalStatus.EXPIRED.value
                await session.commit()
                await crud.close_signal(
                    session, signal, status=SignalStatus.EXPIRED,
                    result="BREAKEVEN", r_multiple=r,
                    pnl_percent=0.0, close_price=price, reason="VAQT TUGADI",
                )
                _hadp = False
                try:
                    _hadp = bool(await self._paper.any_positions(
                        session, signal.id))
                except Exception:  # noqa: BLE001
                    _hadp = True
                if notifier and _hadp:
                    try:
                        await session.refresh(signal)
                        await notifier.send_result(signal)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("[TRACKER] muddat kartasi: %s", exc)
                logger.info("[TRACKER] #%s muddat tugadi (zararsiz) R=%.2f", signal.id, r)
                return True
            await self._finish_signal(
                session, signal, notifier, exit_price=price, r_hint=r,
                reason="VAQT TUGADI",
            )
            logger.info("[TRACKER] #%s muddat tugadi → yopildi R=%.2f", signal.id, r)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.exception("[TRACKER] expiry xatosi #%s: %s", getattr(signal, "id", "?"), exc)
            try:
                await session.rollback()  # v15: buzilgan sessiya keyingi barcha so'rovlarni to'xtatmasin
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
        positions = await self._paper.open_positions(session, signal_id=signal.id)

        # v99: DARAJALAR HIMOYASI — SL kirishning teskari tomonida bo'lsa
        # (eski/nosog'lom signal), pozitsiyalarni kirish narxida yopamiz
        # (0 R, hisob ifloslanmaydi) va signalni BEKOR qilamiz.
        try:
            from app.engine.sizing import levels_side_ok as _LSO99
            if not _LSO99(signal.direction, signal.entry, signal.sl):
                for p in list(positions):
                    try:
                        await self._fill(session, p, float(signal.entry),
                                         reason="RAD_DARAJA")
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("[TRACKER] rad fill: %s", exc)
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

        # v109: +4R/+5R zinapoyasi olib tashlandi — 2 lot oxirgi TP da yopiladi

        def hit_above(level: float) -> bool:
            return (high >= level) if buy else (low <= level)

        def hit_below(level: float) -> bool:
            return (low <= level) if buy else (high >= level)

        # 1) SL — har lot o'z stopida (BE dan keyin kirish)
        sl_closed = []
        still = []
        counted = False

        # v138/v139 (USER TALABI): Agar Exness broker ulangan bo'lsa:
        # Tashqi birja (MEXC) shamlari o'rniga haqiqiy broker holati tekshiriladi.
        _exness_active = False
        _exness_positions_open = False
        try:
            from app.services import broker as _brk
            _b_cfg = await _brk.load_cfg(session)
            from app.services.exness_trader import LEGACY_EXNESS_TRACKER as _LEG
            if _LEG and _brk.is_exness(_b_cfg) and _brk.is_ready(_b_cfg):
                _exness_active = True
                _sig_sym = str(signal.symbol or "").upper().replace("/", "").replace("_", "")
                if _sig_sym.endswith("USDT"):
                    _sig_sym = _sig_sym[:-1]
                # v151: Ko'prikni broker_exness_exec orqali olamiz (har tickda yangi bridge ochmasdan doimiy ulanishdan foydalanamiz)
                from app.services.broker_exness_exec import _fresh_bridge
                _ex_b = _fresh_bridge(_b_cfg)
                _query_ok = False
                _b_poss = []
                if _ex_b:
                    try:
                        _b_poss = await asyncio.wait_for(_ex_b.positions(), timeout=6.0)
                        if _b_poss is not None and isinstance(_b_poss, list):
                            _query_ok = True
                    except Exception as _p_err:
                        logger.debug("[TRACKER] Exness positions query xato: %s", _p_err)

                # Agar to'g'ridan-to'g'ri so'rov javob bermasa, keshdagi pozitsiyalarni olamiz
                if not _query_ok:
                    _b_poss = _b_cfg.get("positions") or []

                _sig_dir = str(signal.direction or "").upper().strip()
                _sig_tickets = getattr(self, "_exness_seen_tickets", {}).get(int(signal.id), set())

                def _is_sig_pos(_bp: dict) -> bool:
                    _bp_sym = str(_bp.get("symbol") or "").upper().replace("/", "").replace("_", "")
                    _bp_type = str(_bp.get("type") or "").upper().strip()
                    _bp_tkt = int(_bp.get("ticket") or 0)
                    _bp_comm = str(_bp.get("comment") or "").strip()

                    # 1. Agar ushbu signalning ochilgan ticketlari ma'lum bo'lsa — faqat o'sha ticketlarni qat'iy olamiz
                    if _sig_tickets and _bp_tkt in _sig_tickets:
                        return True

                    # 2. SINO izohi bo'yicha
                    if "SINO" in _bp_comm:
                        return True

                    # 3. Symbol va Yo'nalish (BUY vs SELL) qat'iy mos kelishi shart!
                    _sym_match = (_sig_sym in _bp_sym or _bp_sym.startswith(_sig_sym) or ("XAU" in _sig_sym and "XAU" in _bp_sym) or __import__("app.services.pairs", fromlist=["x"]).same_symbol(_sig_sym, _bp_sym))
                    _dir_match = (
                        _bp_type == _sig_dir
                        or (_sig_dir == "BUY" and _bp_type in ("0", "BUY"))
                        or (_sig_dir == "SELL" and _bp_type in ("1", "SELL"))
                    )
                    return _sym_match and _dir_match

                _sig_poss = [_bp for _bp in (_b_poss or []) if _is_sig_pos(_bp)]

                # v218: Agar pozitsiya bo'sh ko'rinsa, lekin ilgari ochiq bo'lgan bo'lsa:
                # MT5 serveridan majburiy qayta yangilab (refresh) tekshiramiz — bir lahzalik kesh xatosini yo'qotadi
                if not _sig_poss and int(signal.id) in self._seen_exness_open and _ex_b:
                    try:
                        _refreshed = await asyncio.wait_for(_ex_b.refresh_positions(), timeout=4.0)
                        if _refreshed is not None and isinstance(_refreshed, list):
                            _b_poss = _refreshed
                            _query_ok = True
                            _sig_poss = [_bp for _bp in _b_poss if _is_sig_pos(_bp)]
                    except Exception as _ref_err:
                        logger.debug("[TRACKER] refresh_positions xatosi: %s", _ref_err)

                if _sig_poss:
                    _exness_positions_open = True
                    self._seen_exness_open.add(int(signal.id))
                    self._exness_empty_ticks[int(signal.id)] = 0

                    # v215: Signalga tegishli MT5 ticketlarini eslab qolish
                    _curr_tickets = {int(_bp.get("ticket", 0)) for _bp in _sig_poss if _bp.get("ticket")}
                    if _curr_tickets:
                        if not hasattr(self, "_exness_seen_tickets"):
                            self._exness_seen_tickets = {}
                        self._exness_seen_tickets.setdefault(int(signal.id), set()).update(_curr_tickets)

                    prev_count = self._exness_pos_count.get(int(signal.id), len(_sig_poss))
                    if not hasattr(self, "_exness_max_pos"):
                        self._exness_max_pos = {}
                    _curr_len = len(_sig_poss)
                    if _curr_len > self._exness_max_pos.get(int(signal.id), 0):
                        self._exness_max_pos[int(signal.id)] = _curr_len

                    self._exness_pos_count[int(signal.id)] = len(_sig_poss)

                    # A) MT5 da 2 ta lot ham ochiq tursa — kutamiz, hech qanday xabar chiqarmaymiz
                    if len(_sig_poss) >= 2:
                        logger.info("[TRACKER] #%s Exness MT5 da 2 ta lot ochiq turibdi (%s), kutilmoqda...", signal.id, _curr_tickets)
                        return

                    _target_tp1 = float(getattr(signal, "tp1", 0.0) or 0.0)
                    _target_tp2 = float(getattr(signal, "tp2", 0.0) or getattr(signal, "tp3", 0.0) or 0.0)
                    _buy = str(signal.direction).upper() == "BUY"

                    # B) MT5 da Lot 1 yopilib, Lot 2 hali ochiq tursa (1 ta lot qolgan):
                    _max_seen = self._exness_max_pos.get(int(signal.id), 0)
                    _p1_hit_by_mt5 = (_max_seen >= 2 and len(_sig_poss) == 1)

                    if len(_sig_poss) == 1:
                        _rem_p = _sig_poss[0] if _sig_poss else {}
                        _rem_ticket = int(_rem_p.get("ticket", 0))
                        _rem_sym = str(_rem_p.get("symbol") or signal.symbol or "XAUUSD")
                        _ent_val = float(_rem_p.get("price_open") or _rem_p.get("price") or signal.entry or 0.0)
                        _be_sl = round(_ent_val, 2 if _ent_val > 500 else 5)
                        _rem_sl = float(_rem_p.get("sl") or 0.0)

                        # v226/v228: Lot 2 SL hali Breakeven ga surilmagan bo'lsa — MT5 da surishni kafolatlaymiz (self-healing retry)
                        _needs_be = abs(_rem_sl - _be_sl) > 0.3 or (int(signal.id) not in self._exness_lot1_notified and _p1_hit_by_mt5)

                        if _needs_be and _ex_b:
                            try:
                                res_mod = await asyncio.wait_for(
                                    _ex_b.modify_sl(_rem_sym, "SINO Lot2", sl=float(_be_sl), ticket=_rem_ticket),
                                    timeout=10.0,
                                )
                                logger.info("[TRACKER] Exness Lot 2 ticket=%s BE ga surildi (SL=%.2f, res=%s)", _rem_ticket, _be_sl, res_mod)
                            except Exception as _m_err:
                                logger.warning("[TRACKER] Exness Lot 2 SL modify xatosi: %s", _m_err)

                        if _p1_hit_by_mt5 and int(signal.id) not in self._exness_lot1_notified:
                            self._exness_lot1_notified.add(int(signal.id))

                            # 2. Broker navbatiga ham MODIFY kiritish
                            try:
                                await _brk.enqueue(
                                    session, "MODIFY", symbol=_rem_sym,
                                    side=str(getattr(signal, "direction", "") or "BUY"),
                                    sl=float(_be_sl), comment="SINO Lot2",
                                    signal_id=int(getattr(signal, "id", 0) or 0),
                                )
                            except Exception as _enq_err:
                                logger.debug("[TRACKER] BE enqueue: %s", _enq_err)

                            # 3. Paper DB da ham Lot 2 ni BE ga o'tkazish
                            try:
                                from app.core.enums import PaperStatus
                                p2_open = [p for p in positions if int(getattr(p, "stage", 0) or 0) >= 10 and str(p.status) == PaperStatus.OPEN.value]
                                for p in p2_open:
                                    p.sl = _be_sl
                                    p.sl_moved_to_be = True
                                    p.stage = 11
                                p1_open = [p for p in positions if int(getattr(p, "stage", 0) or 0) < 10 and str(p.status) == PaperStatus.OPEN.value]
                                for p in p1_open:
                                    p.status = PaperStatus.CLOSED.value
                                    p.stage = 1
                                signal.status = SignalStatus.TP1_HIT.value
                                await session.commit()
                            except Exception as _p_sync_err:
                                logger.debug("[TRACKER] Paper DB sync: %s", _p_sync_err)

                            # 4. v226/v228: Lot 1 ning haqiqiy MT5 kvitansiyasini (deals history) olish
                            _lot1_deal = None
                            _lot1_pnl = 0.0
                            _lot1_close_px = 0.0
                            _lot1_tkt = 0
                            _lot1_open_px = _ent_val
                            _lot1_vol = float(_rem_p.get("lot") or 0.01)

                            if _ex_b:
                                try:
                                    _deals_tp1 = await asyncio.wait_for(_ex_b.history_deals(limit=15), timeout=5.0) or []
                                    _sig_tickets = getattr(self, "_exness_seen_tickets", {}).get(int(signal.id), set())
                                    for d in _deals_tp1:
                                        d_pos = int(d.get("position_id") or d.get("order") or 0)
                                        d_tkt = int(d.get("ticket") or 0)
                                        d_prof = float(d.get("profit") or 0.0)
                                        d_entry = str(d.get("entry") or "").upper().strip()
                                        d_sym = str(d.get("symbol") or "").upper()
                                        _sym_match = (signal.symbol or "XAU")[:3].upper() in d_sym

                                        _is_this_sig = bool(_sig_tickets and (d_pos in _sig_tickets or d_tkt in _sig_tickets))
                                        if not _is_this_sig and _sym_match and d_prof != 0.0:
                                            if abs(time.time() - float(d.get("time") or time.time())) < 300:
                                                _is_this_sig = True

                                        if _is_this_sig and (d_entry in ("1", "OUT", "ENTRY_OUT") or d_prof != 0.0):
                                            _lot1_deal = d
                                            _lot1_pnl = d_prof
                                            _lot1_close_px = float(d.get("close_price") or d.get("price") or 0.0)
                                            _lot1_tkt = d_tkt or d_pos
                                            _lot1_open_px = float(d.get("open_price") or _ent_val)
                                            _lot1_vol = float(d.get("lot") or d.get("volume") or _lot1_vol)
                                            break
                                except Exception as _d_err:
                                    logger.debug("[TRACKER] TP1 deal olish xatosi: %s", _d_err)

                            # 5. Dinamik pip matni (+10 pip, +20 pip, +30 pip)
                            from app.engine.sizing import pip_size as _psz_calc
                            _pip_sz = float(_psz_calc(signal.symbol or "XAUUSD") or 0.1)
                            if _lot1_close_px > 0 and _lot1_open_px > 0 and _pip_sz > 0:
                                _p1_pips_num = int(round(abs(_lot1_close_px - _lot1_open_px) / _pip_sz))
                            elif _target_tp1 and _ent_val and _pip_sz:
                                _p1_pips_num = int(round(abs(_target_tp1 - _ent_val) / _pip_sz))
                            else:
                                _p1_pips_num = 30
                            _pip_txt = f"+{_p1_pips_num} pip" if _p1_pips_num > 0 else "+30 pip"

                            no = f"№{signal.signal_no} " if getattr(signal, "signal_no", None) else ""
                            if notifier:
                                _tp1_lines = [
                                    f"🎯 <b>{no}{signal.symbol}</b> — <b>Exness: Lot 1 TP1 da yopildi!</b>",
                                    "━━━━━━━━━━━━━━━━",
                                ]
                                if _lot1_deal:
                                    _p_str = f"{_lot1_pnl:+,.2f}$"
                                    _px_str = f"{_lot1_open_px:,.2f} ➔ {_lot1_close_px:,.2f}" if (_lot1_open_px > 0 and _lot1_close_px > 0) else ""
                                    _tkt_s = f"#{_lot1_tkt}" if _lot1_tkt else ""
                                    _tp1_lines += [
                                        "🧾 <b>Real MT5 kvitansiyasi (Lot 1):</b>",
                                        f"   • Chipta: <code>{_tkt_s}</code> ({_lot1_vol} lot)",
                                        f"   • Narx: <b>{_px_str}</b> ({_pip_txt})",
                                        f"   • Sof foyda: <b>{_p_str}</b>",
                                        "────────────────",
                                    ]
                                else:
                                    _tp1_lines.append(f"🎯 <b>Natija:</b> {_pip_txt}")

                                _tp1_lines += [
                                    f"🛡 <b>Lot 2 Stop Loss'i Breakeven (zararsiz: {format_price(_be_sl)}) darajasiga o'tkazildi!</b>",
                                    f"Lot 2 ochiq holda TP2 sari davom etmoqda.",
                                ]
                                await notifier.send_event("\n".join(_tp1_lines))

                        # QAT'IY: Lot 2 hali MT5 da ochiq turibdi! Signalni HECH QACHON muddatidan oldin yopmaymiz!
                        logger.info("[TRACKER] #%s Exness MT5 da Lot 2 hali ochiq (ticket=%s), kutilmoqda...", signal.id, _rem_ticket)
                        return

                else:
                    # C) MT5 da bu signal bo'yicha pozitsiyalar ro'yxati bo'sh (len(_sig_poss) == 0):
                    if _query_ok and int(signal.id) in self._seen_exness_open:
                        self._exness_empty_ticks[int(signal.id)] = self._exness_empty_ticks.get(int(signal.id), 0) + 1

                    _empty_cnt = self._exness_empty_ticks.get(int(signal.id), 0)

                    # v228: Kamida 3 marta ketma-ket bo'sh ekanligi tasdiqlanishi shart (1s kesh glitch xatosini to'liq yo'qotadi)
                    if _empty_cnt < 3:
                        logger.info("[TRACKER] #%s Exness MT5 da pozitsiya bo'sh ko'rindi (%d/3), tasdiqlash kutilmoqda...", signal.id, _empty_cnt)
                        return

                    # FAQATGINA 3 MARTA TASDIQLANGANIDAN SO'NG — IKKALA LOT HAM MT5 DA YOPILGAN DEB HISOBLANADI!
                    self._seen_exness_open.discard(int(signal.id))
                    self._exness_empty_ticks.pop(int(signal.id), None)
                    self._exness_pos_count.pop(int(signal.id), None)
                    if hasattr(self, "_exness_max_pos"):
                        self._exness_max_pos.pop(int(signal.id), None)
                    lot1_was_notified = (int(signal.id) in self._exness_lot1_notified)
                    self._exness_lot1_notified.discard(int(signal.id))

                    try:
                        # MT5 Deals kvitansiyasini olish
                        _sig_tickets = getattr(self, "_exness_seen_tickets", {}).get(int(signal.id), set())
                        _out_deals = []
                        if _ex_b:
                            try:
                                _deals_chk = await asyncio.wait_for(_ex_b.history_deals(limit=25), timeout=5.0) or []
                                for d in _deals_chk:
                                    d_sym = str(d.get("symbol") or "").upper().replace("/", "").replace("_", "")
                                    d_entry = str(d.get("entry") or "").upper().strip()
                                    d_pos = int(d.get("position_id") or d.get("order") or 0)
                                    d_tkt = int(d.get("ticket") or 0)

                                    _t_match = bool(_sig_tickets and (d_pos in _sig_tickets or d_tkt in _sig_tickets))
                                    _sym_match = (_sig_sym in d_sym or d_sym.startswith(_sig_sym) or ("XAU" in _sig_sym and "XAU" in d_sym) or __import__("app.services.pairs", fromlist=["x"]).same_symbol(_sig_sym, d_sym))

                                    if _sig_tickets:
                                        if _t_match:
                                            _out_deals.append(d)
                                    else:
                                        if _sym_match and (d_entry in ("1", "OUT", "ENTRY_OUT") or float(d.get("profit") or 0.0) != 0.0):
                                            _out_deals.append(d)
                            except Exception as _d_err:
                                logger.debug("[TRACKER] history_deals xatosi: %s", _d_err)
                                _out_deals = []

                        _prev_bal = float(_b_cfg.get("balance") or 0.0)
                        _new_bal = _prev_bal
                        _info = None
                        if _ex_b:
                            try:
                                _info = await asyncio.wait_for(_ex_b.account_info(), timeout=3.0)
                                if _info and _info.get("balance"):
                                    _new_bal = float(_info["balance"])
                            except Exception:
                                pass

                        _ent_f = float(signal.entry or 0.0)
                        _sl_level = float(getattr(signal, "sl", 0.0) or 0.0)
                        _target_tp2 = float(getattr(signal, "tp2", 0.0) or getattr(signal, "tp3", 0.0) or 0.0)
                        _buy = str(signal.direction).upper() == "BUY"

                        _pnl_diff = 0.0
                        _real_exit_px = float(last["close"])

                        if _out_deals:
                            _out_deals = _out_deals[:2]
                            _pnl_diff = round(sum(float(d.get("profit") or 0.0) for d in _out_deals), 2)
                            _last_deal_px = float(_out_deals[0].get("close_price") or _out_deals[0].get("price") or 0.0)
                            if _last_deal_px > 0:
                                _real_exit_px = _last_deal_px

                        if _info and float(_info.get("balance") or 0.0) > 0:
                            await _brk.report(
                                session, _b_cfg.get("token") or "",
                                balance=_new_bal,
                                equity=float(_info.get("equity") or _new_bal),
                                free_margin=float(_info.get("free_margin") or _new_bal),
                                positions=[],
                            )

                        for p in list(positions):
                            await self._fill(session, p, _real_exit_px, count_trade=False, reason="EXNESS_CLOSED")
                        try:
                            from app.services.broker_exness_exec import note_trade_closed
                            note_trade_closed()
                        except Exception:
                            pass

                        _sl_f = float(signal.sl or 0.0)
                        _hit_chan_sl = (_real_exit_px <= _sl_f + 0.3) if _buy else (_real_exit_px >= _sl_f - 0.3) if (_real_exit_px > 0 and _sl_f > 0) else False

                        # v228: Natijani QAT'IY ravishda real MT5 dollar foydasi bo'yicha klassifikatsiya qilish
                        if _pnl_diff > 0.05:
                            _is_win = True
                            _res_str = "WIN"
                            _fin_reason = "TAKE PROFIT (Kanal maqsadi)"
                            signal.status = SignalStatus.TP2_HIT.value
                        elif _pnl_diff < -0.10:
                            _is_win = False
                            _res_str = "LOSS"
                            _fin_reason = "STOP LOSS (Kanal stopi)" if _hit_chan_sl else "Qo'lda / Bozor narxida yopildi (Stopgacha bormadi)"
                            signal.status = SignalStatus.SL_HIT.value
                        else:
                            _is_win = False
                            _res_str = "BREAKEVEN"
                            _fin_reason = "BREAKEVEN (Zararsiz yopildi)"
                            signal.status = SignalStatus.BREAKEVEN.value

                        signal.result = _res_str
                        signal.close_price = _real_exit_px
                        await session.commit()

                        await self._finish_signal(session, signal, notifier,
                                                  exit_price=_real_exit_px,
                                                  reason=_fin_reason,
                                                  exness_deals=_out_deals)
                        return
                    except Exception as _ex_close_err:
                        logger.warning("[TRACKER] Exness auto-close xatosi: %s", _ex_close_err)
                        return

            # QAT'IY HIMOYA: Exness MT5 faol bo'lsa, quyidagi virtual MEXC shamlariga O'TILMAYDI!
            return
        except Exception as _ex_chk_err:
            logger.debug("[TRACKER] Exness check xatosi: %s", _ex_chk_err)

        # v228: Agar Exness faol bo'lsa — virtual sham tekshiruvi to'xtatiladi
        if _exness_active:
            return

        for p in positions:
            sl = float(p.sl or signal.sl)
            # Agar Exness'da bu pozitsiyalar hali ham ochiq turgan bo'lsa,
            # tashqi shamning yolg'on stopi bo'yicha yopilmaydi!
            if _exness_active and _exness_positions_open:
                still.append(p)
                continue

            if hit_below(sl):
                try:
                    # v128 (X3): FOYDGA QULFLANGAN stop (TP1 ga surilgan)
                    # GAP fill qilmasligi kerak — shamning ochilish narxidan
                    # (entrydan pastda) yopilishi mumkin edi (eski xato:
                    # "-0.21R himoya" ko'rinishi). Endi: ASLI stop ("sl") —
                    # gap huquqi bor; himoya/qulf stopi ("tpsl") — har doim
                    # AYNAN stop darajasida bajariladi.
                    _kind128 = ("sl" if not getattr(p, "sl_moved_to_be", False)
                                else "tpsl")
                    await self._fill(session, p, self._px(last, sl, buy, _kind128),
                                     count_trade=not counted,
                                     reason=_sl_reason(p))
                    counted = True
                    sl_closed.append(p)
                except Exception as exc:  # noqa: BLE001
                    logger.error("[TRACKER] SL fill: %s", exc)
            else:
                still.append(p)

        if sl_closed and notifier:
            locked = [p for p in sl_closed if int(getattr(p, "stage", 0) or 0) == 13]
            be_only = all(getattr(p, "sl_moved_to_be", False) for p in sl_closed) and not locked
            _tp1_reached = any(int(getattr(p, "stage", 0) or 0) in (1, 11) for p in sl_closed) or str(getattr(signal, "status", "")) == SignalStatus.TP1_HIT.value
            _part1_done = False
            try:
                from sqlalchemy import select
                from app.database.models.paper import PaperPosition
                from app.core.enums import PaperStatus
                _p1_done_db = (await session.execute(
                    select(PaperPosition.id).where(
                        PaperPosition.signal_id == signal.id,
                        PaperPosition.stage.in_((1, 2)),
                        PaperPosition.status == PaperStatus.CLOSED.value
                    )
                )).first() is not None
                if _p1_done_db:
                    _part1_done = True
            except Exception:
                pass

            if not be_only and not locked:
                word = "−1R STOP"
                _icon = "🛑"
            elif locked:
                word = "🔒 +4R qulfda yopildi (momentum so'ndi)"
                _icon = "🛑"
            elif _part1_done:
                word = f"🛡 2-qism foydali zararsiz stopda (+10 pip) yopildi"
                _icon = "🟢"
            elif _tp1_reached:
                word = "🔒 TP1 stopda yopildi (foyda qulflangan)"
                _icon = "🔒"
            else:
                word = "🛡 Zararsizga surilgan stopda yopildi (Breakeven 0.00$)"
                _icon = "🔵"
            no = f"№{signal.signal_no} " if getattr(signal, "signal_no", None) else ""
            _adm_uid = _get_admin_uid(sl_closed)
            _my_sl_closed = [p for p in sl_closed if p.user_id == _adm_uid] if _adm_uid else sl_closed
            if not _my_sl_closed:
                _my_sl_closed = sl_closed

            await notifier.send_event(
                f"{_icon} <b>{no}{signal.symbol}</b> — {word} ({len(_my_sl_closed)} lot) "
                f"@ {format_price(sl_closed[0].sl)}"
                + ("  · Lot 2 shartiga muvofiq: 4R dan past bo'lmadi." if locked else "")
            )

        positions = still
        if not positions:
            locked = [p for p in sl_closed if int(getattr(p, "stage", 0) or 0) == 13]
            be = any(getattr(p, "sl_moved_to_be", False) for p in sl_closed)
            _part1_done = False
            try:
                from sqlalchemy import select
                from app.database.models.paper import PaperPosition
                from app.core.enums import PaperStatus
                _p1_done_db = (await session.execute(
                    select(PaperPosition.id).where(
                        PaperPosition.signal_id == signal.id,
                        PaperPosition.stage.in_((1, 2)),
                        PaperPosition.status == PaperStatus.CLOSED.value
                    )
                )).first() is not None
                if _p1_done_db:
                    _part1_done = True
            except Exception:
                pass
            _tp1_reached = any(int(getattr(p, "stage", 0) or 0) in (1, 11) for p in sl_closed) or str(getattr(signal, "status", "")) == SignalStatus.TP1_HIT.value
            if not be:
                signal.status = SignalStatus.SL_HIT.value
            elif locked:
                signal.status = SignalStatus.TP4_HIT.value       # v80: 4R qulf
            elif _part1_done:
                signal.status = SignalStatus.TP1_HIT.value
            elif _tp1_reached:
                signal.status = SignalStatus.TP1_HIT.value
            else:
                signal.status = SignalStatus.SL_HIT.value

            if _part1_done:
                _finish_reason = "1-QISM 50P, 2-QISM +10P"
                _finish_rhint = 0.2
            elif be and not _tp1_reached and not locked:
                _finish_reason = "BREAKEVEN"
                _finish_rhint = 0.0
            elif _tp1_reached:
                _finish_reason = "BE (himoya)"
                _finish_rhint = 1.0
            else:
                _finish_reason = ""
                _finish_rhint = -1.0

            await self._finish_signal(
                session, signal, notifier,
                exit_price=float(sl_closed[0].sl) if be else float(signal.sl),
                r_hint=_finish_rhint,
                reason=_finish_reason,
            )
            return

        # 1.5) v136: LOTLAR VA QISMLAR (PARTIAL TP + BREAKEVEN RUNNER - Variant A)
        try:
            from app.engine.sizing import pip_size as _pip_size_be
            from app.services import lot_settings as _LS
            from app.database.models.paper import PaperPosition
            from app.core.enums import PaperStatus
            _cfg_parts = await _LS.get_parts_config(session, None)
            _p1_pips = float(_cfg_parts.get("p1_pips", 30.0) or 30.0)
            _be_enabled = bool(_cfg_parts.get("be_enabled", True))
            _pip_be = _pip_size_be(signal.symbol)
            _be_thresh = _p1_pips * _pip_be
            _ent_val = float(signal.entry or 0.0)
            if _ent_val > 0:
                _cur_gain = (high - _ent_val) if buy else (_ent_val - low)
                if _cur_gain >= _be_thresh:
                    p1_open = [p for p in positions if int(getattr(p, "stage", 0) or 0) < 10 and str(p.status) == PaperStatus.OPEN.value]
                    p2_open = [p for p in positions if int(getattr(p, "stage", 0) or 0) >= 10 and str(p.status) == PaperStatus.OPEN.value]

                    _p1_closed_now = []
                    _p1_money_made = 0.0
                    if p1_open:
                        _p1_target = round(_ent_val + _be_thresh, 2) if buy else round(_ent_val - _be_thresh, 2)
                        _fill_p1_px = self._px(last, _p1_target, buy, "tp")
                        for p in list(p1_open):
                            try:
                                await self._fill(session, p, _fill_p1_px, count_trade=False, reason="PARTIAL_TP")
                                p.stage = 1
                                _p1_closed_now.append(p)
                                _diff = abs(_fill_p1_px - _ent_val)
                                _p1_money_made += _diff * float(p.qty_total or 0.0)
                            except Exception as _exc_f:
                                logger.error("[TRACKER] 1-qism fill: %s", _exc_f)

                    _be_moved = False
                    # v138 (USER TALABI): Stopni kirish narxining o'ziga emas, +10 pip foydaga surish!
                    _pip_val_10 = 10.0 * float(_pip_size_be(signal.symbol or "XAUUSD") or 0.1)
                    _be_sl = round(_ent_val + _pip_val_10, 2 if _ent_val > 500 else 5) if buy else round(_ent_val - _pip_val_10, 2 if _ent_val > 500 else 5)

                    if _be_enabled and p2_open:
                        for p in p2_open:
                            if not getattr(p, "sl_moved_to_be", False):
                                _cur_sl = float(p.sl or signal.sl or 0.0)
                                if (buy and _cur_sl < _be_sl) or ((not buy) and _cur_sl > _be_sl):
                                    p.sl = _be_sl
                                    p.sl_moved_to_be = True
                                    p.stage = 11
                                    _be_moved = True

                    if _p1_closed_now or _be_moved:
                        await session.commit()
                        logger.info("[TRACKER] #%s 1-qism yopildi (%d lot, +%.2f$) / 2-qism BE (+10p) surildi: SL = %.2f",
                                    signal.id, len(_p1_closed_now), _p1_money_made, _be_sl)
                        if notifier:
                            no = f"№{signal.signal_no} " if getattr(signal, "signal_no", None) else ""
                            _adm_uid = 7983784061
                            _own_p1 = [p for p in _p1_closed_now if p.user_id == _adm_uid] if _adm_uid else _p1_closed_now
                            if not _own_p1:
                                _own_p1 = _p1_closed_now
                            _own_p2 = [p for p in p2_open if p.user_id == _adm_uid] if _adm_uid else p2_open
                            if not _own_p2:
                                _own_p2 = p2_open

                            _c1 = len(_own_p1)
                            _l1 = round(float(_own_p1[0].qty_total or 0.0) / 100.0, 2) if _own_p1 else 0.01
                            _c2 = len(_own_p2)
                            _l2 = round(float(_own_p2[0].qty_total or 0.0) / 100.0, 2) if _own_p2 else 0.01
                            _own_money = sum(abs(_fill_p1_px - _ent_val) * float(p.qty_total or 0.0) for p in _own_p1) if _p1_closed_now else 0.0

                            await notifier.send_event(
                                f"🎯 <b>{no}{signal.symbol}</b> — <b>+{_p1_pips:,.0f} pipda Lot 1 yopildi!</b>\n"
                                f"   🛡 Lot 2 Stop Loss'i kirish narxiga surildi (Breakeven: {format_price(_be_sl)}).\n"
                                f"   Bitim endi 100% xavfsiz — zarar xavfi yo'q!"
                            )
                        # v125: broker lot1 close & lot2 modify enqueue
                        if _p1_closed_now:
                            try:
                                from app.services import broker as _brk
                                _cfg_b = await _brk.load_cfg(session)
                                if _brk.is_ready(_cfg_b):
                                    await _brk.enqueue(
                                        session, "CLOSE", symbol=str(getattr(signal, "symbol", "") or ""),
                                        comment="SINO Lot1",
                                        signal_id=int(getattr(signal, "id", 0) or 0))
                            except Exception as _b_err:
                                logger.warning("[BRK] Lot1 close: %s", _b_err)

                        if _be_moved:
                            try:
                                from app.services import broker as _brk
                                _cfg_b = await _brk.load_cfg(session)
                                if _brk.is_ready(_cfg_b):
                                    await _brk.enqueue(
                                        session, "MODIFY", symbol=str(getattr(signal, "symbol", "") or ""),
                                        side=str(getattr(signal, "direction", "") or "BUY"),
                                        sl=float(_be_sl), comment="SINO Lot2",
                                        signal_id=int(getattr(signal, "id", 0) or 0))
                                    # v139/v216: Exness Direct ga to'g'ridan-to'g'ri darhol yuborish (ulangan ko'prik orqali)
                                    from app.services.exness_trader import LEGACY_EXNESS_TRACKER as _LEG2
                                    if _LEG2 and _brk.is_exness(_cfg_b):
                                        from app.services.broker_exness_exec import _fresh_bridge
                                        _ex_b = _fresh_bridge(_cfg_b)
                                        if _ex_b:
                                            await asyncio.wait_for(_ex_b.modify_sl(str(signal.symbol or "XAUUSD"), "SINO Lot2", sl=float(_be_sl)), timeout=10.0)
                            except Exception as _b_err:
                                logger.warning("[BRK] BE modify: %s", _b_err)

                        # Update positions list
                        positions = [p for p in positions if p not in _p1_closed_now]
        except Exception as _exc_be:  # noqa: BLE001
            logger.warning("[TRACKER] 1-qism / breakeven xatosi: %s", _exc_be)

        # 2) TP1 himoya — v125 (USER QOIDASI SL→TP1): TP1 teganda qolgan lot
        #    (Lot2) stopi TP1 ga sudraladi — foyda UNTILEng +1R dan pasaymaydi.
        #    (v116 da BE — kirish narxiga surilardi; user endi aniq TP1 ni so'radi.)
        if any(p.stage in (0, 10) for p in positions) and hit_above(float(signal.tp1)):
            _sl125 = _be_sl_target(signal)
            for p in positions:
                if p.stage in (0, 10):
                    p.sl = _sl125
                    p.sl_moved_to_be = True
                    p.stage = 1 if p.stage < 10 else 11
            if str(signal.status) not in (
                SignalStatus.TP1_HIT.value, SignalStatus.TP2_HIT.value,
                SignalStatus.TP3_HIT.value, SignalStatus.TP4_HIT.value,
            ):
                signal.status = SignalStatus.TP1_HIT.value
            await session.commit()
            if notifier:
                no = f"№{signal.signal_no} " if getattr(signal, "signal_no", None) else ""
                _word125 = ("TP1 da qulflangan" if _sl125 != float(signal.entry)
                            else "kirishda (himoya)")
                await notifier.send_event(
                    f"🔒 <b>{no}{signal.symbol}</b> — <b>TP1 tegndi</b>: Lot 2 stopi "
                    f"{_word125} — foyda {format_price(_sl125)} dan pastga tushmaydi."
                )
            logger.info("[TRACKER] #%s TP1 himoya — Lot2 SL = %.2f", signal.id, _sl125)
            # v125: REAL broker uchun ham — Lot2 stopini TP1 ga o'zgartirish (MODIFY)
            try:
                from app.services import broker as _brk125
                _cfg125 = await _brk125.load_cfg(session)
                if _brk125.is_ready(_cfg125) and _sl125 != float(signal.entry):
                    await _brk125.enqueue(
                        session, "MODIFY", symbol=str(getattr(signal, "symbol", "") or ""),
                        side=str(getattr(signal, "direction", "") or "BUY"),
                        sl=float(_sl125), comment="SINO Lot2",
                        signal_id=int(getattr(signal, "id", 0) or 0))
                    logger.info("[BRK] #%s Lot2 MODIFY navbatga (SL=%.2f)",
                                signal.id, _sl125)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[BRK] MODIFY yuborish: %s", exc)

        # 3) v208 (USER QOIDASI): 2-LOTLI SAVDO MANTIQI (Lot 1 TP1 da, Lot 2 TP2 da)
        # Lot 1 yopilishi bilan Lot 2 Breakeven'ga o'tadi va FAQAT TP2 (yoki BE stopi) da yopiladi!
        # Lot 2 HECH QACHON Lot 1 bilan birga TP1 da yopilib ketmaydi!

        p1_left = [p for p in positions if int(getattr(p, "stage", 0) or 0) < 10 and str(p.status) == PaperStatus.OPEN.value]
        p2_left = [p for p in positions if int(getattr(p, "stage", 0) or 0) >= 10 and str(p.status) == PaperStatus.OPEN.value]

        _target_tp1 = float(getattr(signal, "tp1", 0.0) or 0.0)
        _target_tp2 = float(getattr(signal, "tp2", 0.0) or getattr(signal, "tp3", 0.0) or 0.0)

        # 3.1) Lot 1 TP1 ga yetishi (agar hali yopilmagan bo'lsa):
        if p1_left and _target_tp1 > 0 and hit_above(_target_tp1):
            _px_tp1 = self._px(last, _target_tp1, buy, "tp")
            for p in p1_left:
                try:
                    await self._fill(session, p, _px_tp1, count_trade=False, reason="PARTIAL_TP")
                    p.stage = 1
                except Exception as _p1_err:
                    logger.error("[TRACKER] Lot 1 fill xato: %s", _p1_err)

            # Lot 2 ni Breakeven (+10 pip) ga surish:
            _pip_val_10 = 10.0 * float(_pip_size_be(signal.symbol or "XAUUSD") or 0.1)
            _ent_f = float(signal.entry or 0.0)
            _be_sl = round(_ent_f + _pip_val_10, 2 if _ent_f > 500 else 5) if buy else round(_ent_f - _pip_val_10, 2 if _ent_f > 500 else 5)
            for p in p2_left:
                if not getattr(p, "sl_moved_to_be", False):
                    p.sl = _be_sl
                    p.sl_moved_to_be = True
                    p.stage = 11

            signal.status = SignalStatus.TP1_HIT.value
            await session.commit()

            # v220: Exness MT5 da Lot 2 Stop Loss'ini darhol Breakeven ga surish
            try:
                from app.services import broker as _brk_be
                _cfg_be = await _brk_be.load_cfg(session)
                from app.services.exness_trader import LEGACY_EXNESS_TRACKER as _LEG3
                if _LEG3 and _brk_be.is_ready(_cfg_be) and _brk_be.is_exness(_cfg_be):
                    from app.services.broker_exness_exec import _fresh_bridge
                    _ex_b_be = _fresh_bridge(_cfg_be)
                    if _ex_b_be:
                        await asyncio.wait_for(_ex_b_be.modify_sl(str(signal.symbol or "XAUUSD"), "SINO Lot2", sl=float(_be_sl)), timeout=8.0)
            except Exception as _b_be_err:
                logger.debug("[TRACKER] MT5 Lot 2 BE modify xatosi: %s", _b_be_err)

            from app.engine.sizing import pip_size as _psz_calc_p
            _pip_sz_p = float(_psz_calc_p(signal.symbol or "XAUUSD") or 0.1)
            _p1_pips_p = int(round(abs(_target_tp1 - _ent_f) / _pip_sz_p)) if (_target_tp1 and _ent_f and _pip_sz_p) else 30
            _pip_txt_p = f"+{_p1_pips_p} pip" if _p1_pips_p > 0 else "+30 pip"

            no = f"№{signal.signal_no} " if getattr(signal, "signal_no", None) else ""
            if notifier:
                await notifier.send_event(
                    (f"🎯 <b>{no}{signal.symbol}</b> — <b>Lot 1 TP1 ({_pip_txt_p}) da yopildi!</b>\n"
                     f"   🛡 <b>Lot 2 Stop Loss'i Breakeven darajasiga surildi ({format_price(_be_sl)})!</b>\n"
                     f"   Lot 2 ochiq holda TP2 ({format_price(_target_tp2)}) sari davom etmoqda.")
                )
            logger.info("[TRACKER] #%s Lot 1 TP1 da yopildi, Lot 2 BE ga surildi, TP2 kutilyapti", signal.id)

        # 3.2) Lot 2 TP2 ga yetishi (oxirgi Take Profit):
        # Lot 2 FAQATGINA _target_tp2 ga yetgandagina yopiladi!
        p2_active = [p for p in positions if int(getattr(p, "stage", 0) or 0) >= 10 and str(p.status) == PaperStatus.OPEN.value]
        if p2_active and _target_tp2 > 0 and hit_above(_target_tp2):
            _px_tp2 = self._px(last, _target_tp2, buy, "tp")
            for p in p2_active:
                try:
                    await self._fill(session, p, _px_tp2, count_trade=False, reason="TP_HIT")
                    p.stage = 12
                except Exception as _p2_err:
                    logger.error("[TRACKER] Lot 2 fill xato: %s", _p2_err)

            signal.status = SignalStatus.TP2_HIT.value
            await session.commit()

            no = f"№{signal.signal_no} " if getattr(signal, "signal_no", None) else ""
            if notifier:
                await notifier.send_event(
                    f"🎯 <b>{no}{signal.symbol}</b> — <b>TP2 tegdi!</b> Lot 2 to'liq foyda bilan yopildi @ {format_price(_target_tp2)}."
                )
            logger.info("[TRACKER] #%s Lot 2 TP2 da yopildi: %.2f", signal.id, _target_tp2)
            await self._finish_signal(session, signal, notifier,
                                      exit_price=_target_tp2,
                                      reason="LOT1 TP1, LOT2 TP2")
            return

    async def _finish_signal(self, session, signal, notifier, *,
                             exit_price: float, r_hint: float | None = None,
                             reason: str = "",
                             exness_deals: list | None = None) -> None:
        sid = int(getattr(signal, "id", 0) or 0)
        if sid and sid in self._finished_signals:
            logger.info("[TRACKER] #%s signal allaqachon finish qilingan, dublikat to'xtatildi", sid)
            return
        left = await self._paper.open_positions(session, signal_id=signal.id)
        if left:
            return
        if signal.r_multiple is not None and not signal.is_active:
            if sid:
                self._finished_signals.add(sid)
            return
        if sid:
            self._finished_signals.add(sid)
            self._seen_exness_open.discard(sid)
            self._exness_empty_ticks.pop(sid, None)
            self._exness_pos_count.pop(sid, None)
            self._exness_lot1_notified.discard(sid)
        signal.is_active = False
        # HAQIQIY natija: yopilgan lotlardan hisoblanadi (taxmin emas).
        # Aks holda karta "ZARARSIZ +0.00R" deb yozib, pul esa +300$ ko'rsatardi.
        r = None
        try:
            info = await self._paper.signal_pnl(session, signal.id)
            if info.get("lots"):
                r = float(info.get("r_avg") or 0.0)
                avg_exit = info.get("avg_exit")
                if avg_exit:
                    exit_price = float(avg_exit)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[TRACKER] natija hisobi: %s", exc)
        if r is None:
            r = r_hint
        if r is None:
            st = str(signal.status or "")
            r = {"TP5_HIT": 4.0, "TP4_HIT": 3.5, "TP3_HIT": 3.0, "SL_HIT": -1.0,
                 "EXPIRED": 0.0}.get(st, 0.0)
        result = classify_result(r)
        try:
            status = SignalStatus(signal.status)
        except Exception:  # noqa: BLE001
            status = SignalStatus.TP3_HIT if (r or 0) > 0 else SignalStatus.SL_HIT
        if status in (
            SignalStatus.CREATED, SignalStatus.ACTIVE,
            SignalStatus.TP1_HIT, SignalStatus.TP2_HIT,
        ):
            status = SignalStatus.TP3_HIT if (r or 0) > 0 else SignalStatus.SL_HIT
        # Narx bo'yicha % — kirishdan HAQIQIY chiqish narxigacha
        pnl_pct = 0.0
        try:
            if exit_price and signal.entry:
                diff = float(exit_price) - float(signal.entry)
                if str(signal.direction).upper() == "SELL":
                    diff = -diff
                pnl_pct = round(diff / float(signal.entry) * 100, 3)
            else:
                risk_frac = abs(signal.entry - signal.sl) / signal.entry if signal.entry else 0.0
                pnl_pct = round(r * risk_frac * 100, 3)
        except Exception:  # noqa: BLE001
            pnl_pct = 0.0
        await crud.close_signal(
            session, signal, status=status, result=result,
            r_multiple=r, pnl_percent=pnl_pct, close_price=exit_price,
            reason=(reason or _REASON_BY_STATUS.get(str(signal.status or ""), "")),
        )
        await self._update_strategy_stats(session, signal, r)

        # v151: Signal yopilganda — Exness'da ham pozitsiyalar yopilishini ta'minlash
        try:
            from app.services import broker as _brk_fin
            _cfg_fin = await _brk_fin.load_cfg(session)
            if _brk_fin.is_ready(_cfg_fin):
                await _brk_fin.enqueue(
                    session, "CLOSE", symbol=str(getattr(signal, "symbol", "") or ""),
                    comment="SINO",
                    signal_id=int(getattr(signal, "id", 0) or 0))
        except Exception as _b_fin_err:
            logger.debug("[TRACKER] Exness finish close enqueue: %s", _b_fin_err)
        # v103: SAVDO OCHILMAGAN bo'lsa NATIJA kartasi YUBORILMAYDI
        # (bekor/rad/muddat kartalari userga spam qilmasligi kerak).
        _had = False
        try:
            _had = bool(await self._paper.any_positions(session, signal.id))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[TRACKER] v103 positions: %s", exc)
            _had = True
        _rs0 = str(reason or "")
        _silent = (not _had) and (
            str(result or "").upper() in ("CANCELLED", "BREAKEVEN")
            or _rs0.startswith("BEKOR") or _rs0.startswith("RAD")
            or _rs0.startswith("VAQT"))
        if notifier and not _silent:
            try:
                await session.refresh(signal)
                await notifier.send_result(signal, exness_deals=exness_deals)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[TRACKER] result: %s", exc)
        elif notifier and _silent:
            logger.info("[TRACKER] v103 #%s karta yo'q (savdo ochilmagan, "
                        "sabab: %s)", signal.id, _rs0[:40])
        logger.info("[TRACKER] #%s signal yopildi %s R=%.2f", signal.id, result, r)

    async def _update_strategy_stats(self, session: AsyncSession, signal: Signal,
                                     r: float) -> None:
        confirmations = await crud.get_confirmations(session, signal.id)
        voters = [c for c in confirmations if c.direction == signal.direction]
        if not voters:
            return
        for c in voters:
            stat = await session.scalar(
                select(StrategyStat).where(StrategyStat.strategy_name == c.strategy_name)
            )
            if stat is None:
                stat = StrategyStat(
                    strategy_name=c.strategy_name[:40],
                    display_name=(c.reason or c.strategy_name)[:80],
                    is_active=True, weight=1.0,
                )
                session.add(stat)
                await session.flush()
            stat.total_signals += 1
            stat.sum_r += r
            if r > 0.05:
                stat.wins += 1
                stat.gross_profit_r += r
            elif r < -0.05:
                stat.losses += 1
                stat.gross_loss_r += r
            else:
                stat.breakeven += 1
        await session.commit()

    async def cancel_opposite(self, session: AsyncSession, signal: Signal,
                              close_price: float) -> None:
        skip_id = getattr(signal, "id", None)
        opens = await crud.get_active_signals(session, signal.symbol)
        for opp in opens:
            if skip_id and opp.id == skip_id:
                continue
            if (opp.quality_mode or "").upper() != "CHANNEL":
                continue
            for i, pos in enumerate(await self._paper.open_positions(session, signal_id=opp.id)):
                try:
                    await self._fill(session, pos, close_price, count_trade=(i == 0),
                                     reason="BEKOR (yangi signal)")
                except Exception as exc:  # noqa: BLE001
                    logger.error("[TRACKER] flip: %s", exc)
            await crud.close_signal(
                session, opp, status=SignalStatus.CANCELLED,
                result="CANCELLED", r_multiple=0.0,
                pnl_percent=0.0, close_price=close_price,
                reason="BEKOR (yangi signal)",
            )
            logger.info("[TRACKER] #%s yopildi (yangi signal)", opp.id)
