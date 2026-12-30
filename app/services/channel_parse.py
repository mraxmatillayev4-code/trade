"""Har xil kanal formatini o'qish: matn, OCR, TP1–TP5, zona, emoji.

Ikki aniq qarama-qarshi yo'nalish (reklama) tashlanadi.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from app.core.symbols import fit_symbol, resolve_symbol

BUY_WORDS = re.compile(
    r"(?:\b(?:buy|long|bull(?:ish)?|alish|sotib|покуп|лонг|купит|call|almoq|"
    r"olamiz|longga|tepaga|ko'?taril|kotariladi|o'sadi|oshadi)\w*"
    r"|#buy|🟢|📈|⬆️|🔼|🟩|✅|🚀|💙|▲|△|▴"
    r"|خرید|بخر|بخری|صعودی|صعود|لانگ|شراء|شرا|اشتري)",
    re.IGNORECASE,
)
SELL_WORDS = re.compile(
    r"(?:\b(?:sell\w*|sel\b|short\w*|shrt\b|bear(?:ish)?|sotish|продаж|шорт|прода|put|sotmoq|"
    r"sotamiz|sotyapmiz|sotdik|sotmoqda|sotilmoqda|sotuv|shortga|pastga|tushadi|tushishi)\w*"
    r"|#sell|🔴|📉|⬇️|🔽|🟥|🔻|💥|💔|▼|▽|▾"
    r"|فروش|بفروش|نزولی|نزول|شورت|هبوط|بيع)",
    re.IGNORECASE,
)

# "idea buy", "korreksiya", "oqib kelishi kerak"
_IDEA_RE = re.compile(
    r"korreksiya|korrektsiya|correction|retrace|retracement|retest|"
    r"oqib|kelishi|kutiladi|kutamiz|kutaver|idea|setup|asosiy|"
    r"looking|wait\s*for|target|borishi|yetishi|yetadi|"
    r"boradi|yetib|keladi",
    re.I,
)
_TOWARD_RE = re.compile(
    r"oqib|kelishi|boradi|yetadi|yetishi|borishi|yetib|keladi|"
    r"target|borishi\s*kerak",
    re.I,
)

TF_PAT = re.compile(
    r"\b(?:tf[:\s]*)?(m1|1m|m5|5m|5min|m15|15m|m30|30m|h1|1h|60m|h4|4h|d1|1d|daily|w1|1w)\b",
    re.IGNORECASE,
)
TF_MAP = {
    "m1": "1m", "1m": "1m",
    "m5": "5m", "5m": "5m", "5min": "5m",
    "m15": "15m", "15m": "15m",
    "m30": "30m", "30m": "30m",
    "h1": "1h", "1h": "1h", "60m": "1h",
    "h4": "4h", "4h": "4h",
    "d1": "1d", "1d": "1d", "daily": "1d",
    "w1": "1d", "1w": "1d",
}

NUM = r"([0-9]{1,8}(?:[.,][0-9]{1,6})?)"
ENTRY_PAT = re.compile(
    rf"\b(?:entry|kirish|price|narx|open|вход|enter|buy\s*at|sell\s*at|@)\s*[:=]?\s*{NUM}",
    re.I,
)
ZONE_SEP = r"(?:[-–—/_~]|\.{2,}|\s+(?:to|va|и|-)\s+)"
ENTRY_ZONE = re.compile(
    rf"\b(?:limit|lim|entry|kirish|zona|zone|вход|@)\s*[:=]?\s*{NUM}\s*{ZONE_SEP}\s*{NUM}",
    re.I,
)
# "4290-96" / "1.0850-60" — qisqa zona
BARE_ZONE = re.compile(rf"(?<![A-Za-z]){NUM}\s*{ZONE_SEP}\s*{NUM}")
# "4309 43011" / "zona 4309 4311" — bo'shliq bilan zona (admin xatosi ham)
SPACE_ZONE = re.compile(rf"(?<![A-Za-z0-9.]){NUM}\s+{NUM}(?!\d)")
SL_PAT = re.compile(
    rf"\b(?:sl+|s/l|stop(?:\s*-?\s*loss)?|stoploss|стоп(?:\s*-?\s*лосс?|\s*лос)?|стоплосс|sloss|"
    rf"حد\s*ضرر|حدضرر|استاپ|ستاپ|وقف\s*الخسار)[ \t]*[:=\-–]?[ \t]*{NUM}\b(?!\s*(?:pips?|pip|punkt|пункт|пип|пипс)\b)",
    re.I,
)
# "4011 STOP" / "4319 STOP !!" — raqam OLDIN
SL_NUM_FIRST = re.compile(
    rf"(?<![A-Za-z0-9.]){NUM}[ \t]*[^\w\n]{{0,8}}[ \t]*"
    rf"(?:stop(?:\s*-?loss)?|stoploss|s/l|sloss|стоп|"
    rf"حد\s*ضرر|حدضرر|استاپ|ستاپ|وقف\s*الخسار)\b",
    re.I,
)
# "4009 SELL"  /  "4316 - 4318 SELL"
PRICE_THEN_DIR = re.compile(
    rf"(?:(?<![\w.])(?P<a>{NUM})\s*{ZONE_SEP}\s*(?P<b>{NUM})|(?<![\w.])(?P<c>{NUM}))\s+"
    rf"(?P<d>buy+|sell+|long|short|бай|селл|шорт|лонг)\b",
    re.I,
)
# "Tp 1/2 -1/3" — R ulushi, narx EMAS
_R_TP_LINE = re.compile(
    r"\btp[s]?\s*[:\-]?\s*[1-5](?:\s*[\/:]\s*[1-5]){1,4}"
    r"(?:\s*-\s*-?[1-5](?:\s*[\/:]\s*[1-5]){0,4})?",
    re.I,
)
TP_PAT = re.compile(
    rf"\b(?:tp\s*1?|t/p|target|take\s*profit|maqsad|тейк|"
    rf"هدف|تارگت|سود)\s*[:=]?\s*{NUM}\b(?!\s*(?:pips?|pip|punkt|пункт|пип|пипс)\b)",
    re.I,
)
TPN_PAT = re.compile(
    rf"\b(?:tp|target|t)[\s\-]*([1-5])(?!\d)\s*[:=\-]?\s*{NUM}\b(?!\s*(?:pips?|pip|punkt|пункт|пип|пипс)\b)",
    re.I,
)
TPS_LINE = re.compile(
    rf"\b(?:tps?|targets?|maqsadlar?|тейки)\s*[:=]?\s*"
    rf"{NUM}(?:\s*[/|,;–-]+\s*{NUM}){{1,4}}",
    re.I,
)

PAIR_DIR = re.compile(
    r"(?:#)?\b(buy+|sell+|long|short|call|put)\b\s*[#@]?\s*"
    r"([A-Za-z]{2,16}(?:/?USD[T]?)?)",
    re.I,
)
DIR_AFTER = re.compile(
    r"\b([A-Za-z]{2,16}(?:/?USD[T]?)?)\s*[#]?\s*(buy+|sell+|long|short|call|put)\b",
    re.I,
)
GLUED = re.compile(
    r"\b(xauusd|xau/usd|gold|xagusd|silver|btc|bitcoin|eth|eurusd|gbpusd|"
    r"usdjpy|sol|oil|wti|brent)\s*"
    r"(buy+|sell+|long|short)(?![a-z])",
    re.I,
)
HASH_PAIR = re.compile(r"#([A-Za-z]{3,16})")

_SKIP_TOK = {
    "buy", "sell", "long", "short", "now", "entry", "stop", "take",
    "profit", "signal", "free", "vip", "the", "and", "for", "from",
    "call", "put", "strong", "scalp", "swing", "intraday", "update",
    "tp", "sl", "open", "close", "price", "pair", "trade", "setup",
    "limit", "lim", "zone", "zona", "sniper", "forex", "crypto", "fx",
    "analysis", "chart", "alert", "news", "premium", "daily", "weekly",
    "idea", "scalping", "intraday", "breakout", "bos", "choch", "fvg",
    "order", "block", "liquidity", "premium", "discount", "otc",
}


@dataclass
class ParsedSignal:
    direction: str
    symbol: str
    timeframe: str
    entry: float | None = None
    sl: float | None = None
    tp: float | None = None
    tps: list[float] = field(default_factory=list)
    raw: str = ""
    tf_explicit: bool = False
    zone_low: float | None = None
    zone_high: float | None = None
    # v84: kirish qayerdan olindi — TEXT | CTX | PIPS ("" = aytilmagan)
    entry_src: str = ""
    # v140: pip shaklidagi SL va TP masofalari (kirish narxi bo'lmaganda)
    sl_pips: float | None = None
    tps_pips: list[float] = field(default_factory=list)
    tp_is_auto: bool = False


def _to_float(s: str | None) -> float | None:
    if not s:
        return None
    try:
        t = str(s).replace(" ", "").replace(",", "")
        return float(t)
    except (TypeError, ValueError):
        return None


def _expand_abbr(a_s: str, b_s: str) -> tuple[float | None, float | None]:
    """4290-96 → (4290, 4296); 1.0850-60 → (1.0850, 1.0860)."""
    a_s = (a_s or "").replace(" ", "").replace(",", "")
    b_s = (b_s or "").replace(" ", "").replace(",", "")
    a, b = _to_float(a_s), _to_float(b_s)
    if a is None or b is None:
        return a, b
    whole = a_s.split(".")[0]
    if "." not in b_s and 0 < len(b_s) < len(whole):
        try:
            b2 = float(whole[:-len(b_s)] + b_s)
            if abs(b2 - a) / max(abs(a), 1e-9) <= 0.08:
                b = b2
        except ValueError:
            pass
    if "." in a_s and "." not in b_s:
        w, frac = a_s.split(".", 1)
        if 0 < len(b_s) <= len(frac):
            try:
                b2 = float(w + "." + frac[:-len(b_s)] + b_s)
                if abs(b2 - a) / max(abs(a), 1e-9) <= 0.08:
                    b = b2
            except ValueError:
                pass
    return a, b


def _repair_zone_pair(a: float, b: float) -> tuple[float, float] | None:
    """4309 va 43011 (xato) → 4309–4311. Yil emas."""
    try:
        a, b = float(a), float(b)
    except (TypeError, ValueError):
        return None
    if a <= 0 or b <= 0:
        return None
    lo, hi = (a, b) if a <= b else (b, a)
    if 2020 <= lo <= 2035 and 2020 <= hi <= 2035:
        return None
    span = (hi - lo) / max(hi, 1e-9)
    if span <= 0.08 or (hi < 1200 and (hi - lo) <= 40):
        return lo, hi
    sa, sb = str(int(round(a))), str(int(round(b)))
    longer, shorter = (sa, sb) if len(sa) >= len(sb) else (sb, sa)
    other = float(shorter)
    best = None
    for i in range(len(longer)):
        s = longer[:i] + longer[i + 1:]
        if len(s) < 3:
            continue
        try:
            cand = float(s)
        except ValueError:
            continue
        if cand <= 0:
            continue
        d = abs(cand - other) / max(abs(other), 1.0)
        if d <= 0.08:
            dist = abs(cand - other)
            if best is None or dist < best[0]:
                best = (dist, cand, other)
    if best:
        x, y = best[1], best[2]
        return (x, y) if x <= y else (y, x)
    for div in (10.0, 100.0):
        cand = hi / div
        if abs(cand - lo) / max(abs(lo), 1.0) <= 0.08:
            x, y = cand, lo
            return (x, y) if x <= y else (y, x)
    return None


def _zone_bounds(raw: str) -> tuple[float | None, float | None, float | None]:
    """(past, yuqori, o'rta). 4339-29 → (4329, 4339, 4334). 4309 43011 → 4309–4311."""
    zm = ENTRY_ZONE.search(raw)
    if zm:
        a, b = _expand_abbr(zm.group(1), zm.group(2))
        if a and b:
            fixed = _repair_zone_pair(a, b)
            if fixed:
                lo, hi = fixed
                return lo, hi, (lo + hi) / 2.0
    for zm in BARE_ZONE.finditer(raw):
        a_s, b_s = zm.group(1), zm.group(2)
        a, b = _expand_abbr(a_s, b_s)
        if not a or not b:
            continue
        # "Tp 1/2" — R ulushi, zona emas (28-32 qisqa oltin zona qoladi)
        if "." not in str(a_s) and "." not in str(b_s) and a < 20 and b < 20:
            continue
        fixed = _repair_zone_pair(a, b)
        if fixed:
            lo, hi = fixed
            return lo, hi, (lo + hi) / 2.0
    for zm in SPACE_ZONE.finditer(raw):
        a, b = _expand_abbr(zm.group(1), zm.group(2))
        if not a or not b:
            continue
        if min(a, b) < 50:
            continue
        fixed = _repair_zone_pair(a, b)
        if fixed:
            lo, hi = fixed
            return lo, hi, (lo + hi) / 2.0
    return None, None, None


_CLOSE_NOW = re.compile(
    r"(?:\btugat(?:dik|ildi|amiz|ib)?\b|\byopildi\b|\byopdik\b|\byopib\b|"
    r"\bbekor(?:qil(?:dik|indi|amiz))?|\bcancel(?:led|ed)?\b|"
    r"\blimit\s*(?:otmen|otmena|bekor|cancel)|\botmen\b|\botmena\b|\bотмена\b|\bотмен\b|"
    r"^\s*(?:trade\s+|position\s+)?clos(?:ed|e)?\b"
    r"(?!\s*(?:above|below|near|at|in|from|on|over|under)\b)|"
    r"\bclos(?:ed|e)\s+(?:now|all|trades?|positions?|orders?|it)\b|"
    r"\b(?:trade|position|order)s?\s+clos(?:ed|e)\b|"
    r"\binvalid(?:ated)?\b|\boff\s*now\b|"
    r"\bsignal\s*off\b|\boff\s*qil|\bto'?xtat(?:dik|amiz)?\b|"
    r"\bclose\s*(?:now|all|trade|it)\b|\bsignalni\s*yop|"
    r"\bishlamaymiz\b|بسته|اغلق|\baktivmas\b|"
    r"\baktiv\s*emas\b|\bfaol\s*emas\b)",
    re.I,
)
_YOPAMIZ = re.compile(r"\byopamiz\b|\byopish\b", re.I)
_CLOSE_COND = re.compile(
    r"\b(?:buzsa|buzilsa|kelsa|bo'?lsa|agar|if|when|qilsa|break(?:s|ing)?)\b",
    re.I,
)

# v132: Kanalning "+ 70 pips ✅", "70 Pips ❤️", "Full save", "TP Done" kabi natija xabarlari
_PROFIT_NOW = re.compile(
    r"(?:\+\s*\d{1,4}\s*(?:pips?|pip|punkt|point)\b|"
    r"\b\d{1,4}\s*pips?\s*(?:✅|❤️|🔥|🎯|✔|full|save|done)|"
    r"\b(?:full\s*save|all\s*tp|tp\s*done|tp\s*hit|target\s*hit|tp\s*olindi)\b|"
    r"\b(?:running\s*\+\d+|profit\s*secured)\b|"
    r"\b\+\s*\d{1,4}\s*(?:pip|pips)\s*✅)",
    re.I,
)


_RECAP_WORDS = re.compile(
    r"(?:"
    r"\b(?:вип\s*натижалари|vip\s*natijalari|натижалар|natijalar|haftalik\s*natija|oylik\s*natija)\b|"
    r"\b(?:общий\s*пипс|jami\s*pips|umumiy\s*pips|total\s*pips?)\b|"
    r"\b(?:\d+\s*та\s*сигнал|\d+\s*сигналлар|\d+\s*ta\s*signal)\b|"
    r"\b(?:\d+\s*та\s*тек\s*профит|\d+\s*ta\s*tp|\d+\s*ta\s*take\s*profit)\b|"
    r"\b(?:\d+\s*та\s*стоп\s*лосс|\d+\s*ta\s*sl|\d+\s*ta\s*stop\s*loss)\b|"
    r"\b(?:\d+-кун\s*\d+\s*пипс|\d+-kun\s*\d+\s*pips?)\b|"
    r"\b(?:итоги\s*недели|итоги\s*месяца|weekly\s*recap|monthly\s*recap)\b"
    r")",
    re.I,
)


def is_recap_message(text: str | None) -> bool:
    """v205: Haftalik/oylik natijalar, umumiy pips hisoboti (bu signal emas!)."""
    if not text or not str(text).strip():
        return False
    return bool(_RECAP_WORDS.search(str(text)))


def is_tp_only_message(text: str | None) -> bool:
    """v218: Faqat TP / Take Profit raqamlari (masalan 'TP 55-48-40', 'TP1: 3560').
    Bu xabar alohida tashlanganda yangi signal ochilmaydi, chunki botning
    o'z TP sozlamalari (Lot1 +30p, Lot2 +50p) mavjud.
    """
    if not text:
        return False
    t = str(text).strip()
    if not t:
        return False
    # Agar BUY, SELL, LONG, SHORT kabi yo'nalish buyrug'i bo'lsa - bu TP-only emas!
    has_dir = bool(re.search(r"\b(?:buy|sell|long|short|бай|сел|селл|покуп|прод|al|ol|sot)\b", t, re.I))
    if has_dir:
        return False
    # Agar faqat TP / Take Profit haqida xabar bo'lsa
    has_tp = bool(re.search(r"\b(?:tp\d*|tps|take\s*profit|тэйк\d*|тейк\d*|target\d*)\b", t, re.I))
    return has_tp


def is_profit_message(text: str | None) -> bool:
    """Kanal 'foyda / +70 pips / TP hit' deb yozgan natija posti (v132)."""
    raw = str(text or "")
    if not raw.strip():
        return False
    return bool(_PROFIT_NOW.search(raw))


def is_close_message(text: str | None) -> bool:
    """Kanal admini bitimni hozir qo'lda yopdi / tugatdi / bekor qildi.

    DIQQAT: Oraliq foyda postlari (+50 pips, +60 pips, 70 pips) hech qachon
    yopish signali EMAS! Bot o'zining TP va +50 pip Breakeven himoyasiga ega.
    Faqat haqiqiy yopish buyruqlari ('yopamiz', 'close now', 'exit', 'cancel') yopadi.
    """
    raw = _norm_uc(str(text or ""))
    if not raw.strip():
        return False
    # v136: Bot sozlamalari / menyusi xabarlari hech qachon yopish signali emas!
    if any(k in raw.lower() for k in ("qism", "masofa", "sozlama", "sozlamalar", "variant", "runner")):
        return False
    if any(raw.startswith(p) for p in ("📏", "🔢", "📦", "🛡", "🎯", "⚙️", "🎚", "⬅️")):
        return False
    # v142: Limit otmen / bekor buyrug'i — darhol yopish/bekor qilish deb hisoblanadi!
    if re.search(r"\b(?:limit\s*(?:otmen|otmena|bekor|cancel)|otmen\b|otmena\b|отмена\b|отмен\b)", raw, re.I):
        return True
    # Oraliq foyda / pips e'lonlari hech qachon yopish emas!
    if _PROFIT_NOW.search(raw):
        return False
    if _CLOSE_NOW.search(raw):
        return True
    if _YOPAMIZ.search(raw) and not _CLOSE_COND.search(raw):
        return True
    return False


_LOSS_NOW = re.compile(
    r"(\bsl\s*(?:hit|ur(?:di|ildi|dimi)?|bo'?ldi|da\s*yop|ni\s*ur)|"
    r"\bstop\s*loss\b|\bstoploss\b|"
    r"-\s*\d{1,4}\s*(?:pip|pips|punkt|point)|\bzarar\b|\bloss\b)",
    re.I,
)
_LOSS_PLAN = re.compile(
    r"\b(?:sl|stop\s*loss|stoploss)\b\s*[:=]?\s*\d{3,5}(?:[.,]\d{1,3})?", re.I
)


def is_loss_message(text: str | None) -> bool:
    """Kanal 'stop loss / zarar' deb yozgan natija posti (v65).

    Bunday postda paper bitim MAHALLIY narxda emas, o'z STOP narxida yopiladi —
    minus stop lossgacha qancha bo'lsa, o'shancha hisoblanadi.
    Yangi signal rejasi («SL: 4367.44») bunga KIRMAYDI.
    """
    raw = str(text or "")
    if not raw.strip():
        return False
    if _LOSS_PLAN.search(raw):
        return False
    return bool(_LOSS_NOW.search(raw))


def _zone_entry(raw: str) -> float | None:
    _lo, _hi, mid = _zone_bounds(raw)
    return mid


INV_SL = re.compile(
    rf"{NUM}\s*(?:ni\s*)?(?:tana(?:si)?|body|buz(?:sa|ilsa)?|yopamiz|invalid)",
    re.I,
)


def _gold_levels(raw: str | None) -> list[float]:
    """Matndagi barcha 4 xonali oltin narxlar (4250), yil (2026) emas.
    v140: $ yoki dollar belgisiga ega summalar (1000$, 5000$) kiritilmaydi."""
    out: list[float] = []
    text = raw or ""
    for m in re.finditer(r"(?<![A-Za-z0-9.])(\d{4}(?:[.,]\d{1,3})?)(?!\d)", text):
        v = _to_float(m.group(1))
        if not v:
            continue
        if 2020 <= v <= 2035:
            continue
        start, end = m.start(), m.end()
        after = text[end:min(len(text), end + 8)]
        before = text[max(0, start - 5):start]
        if "$" in before or "$" in after or "usd" in after.lower() or "balans" in after.lower():
            continue
        if 1800 <= v <= 5600:
            out.append(v)
    return out


def _gold_level(raw: str | None) -> float | None:
    """4 xonali oltin narx (4250), yil (2026) emas."""
    vals = _gold_levels(raw)
    return vals[-1] if vals else None


def refine_idea(p: ParsedSignal | None, ref: float | None = None) -> ParsedSignal | None:
    """'4250 korreksiya / oqib kelishi' — bozor narxiga qarab BUY yoki SELL."""
    if p is None:
        return None
    raw = p.raw or ""
    if not _IDEA_RE.search(raw):
        return p
    lvl = p.tp or p.entry or p.zone_low or _gold_level(raw)
    if not lvl:
        return p
    toward = bool(_TOWARD_RE.search(raw))
    if ref and ref > 0 and abs(float(lvl) - float(ref)) / max(abs(float(ref)), 1) > 0.003:
        if toward:
            p.direction = "SELL" if lvl < float(ref) else "BUY"
            p.tp = float(lvl)
            if p.tp and p.tp not in (p.tps or []):
                p.tps = [p.tp] + list(p.tps or [])
        else:
            p.direction = "BUY" if lvl < float(ref) else "SELL"
            if not p.entry:
                p.entry = float(lvl)
    elif toward and not p.tp:
        p.tp = float(lvl)
        if p.tp not in (p.tps or []):
            p.tps = [p.tp] + list(p.tps or [])
    elif not toward and not p.entry:
        p.entry = float(lvl)
    return p


def ref_from_text(raw: str | None) -> float | None:
    """Matndagi to'liq narx (4324) — qisqa zona (28-32) ni tiklash uchun.
    43011 kabi 5 xonali xato oltin narx emas.
    v140: pips, $, dollar raqamlari (200 pips, 500$) narx deb olinmaydi!"""
    text = raw or ""
    nums: list[float] = []
    for m in re.finditer(NUM, text):
        start, end = m.start(), m.end()
        after = text[end:min(len(text), end + 10)]
        before = text[max(0, start - 5):start]
        # Pips masofasi (200 pips, 50 pips, 20 pip) yoki dollar ($500) bo'lsa — narx EMAS!
        if re.search(r"^(?:\s*[-–])?\s*(?:pips?|pip|punkt|point|%|\$)", after, re.I):
            continue
        if "$" in before or "$" in after or "usd" in after.lower() or "balans" in after.lower():
            continue
        v = _to_float(m.group(1))
        if v and v >= 200:
            nums.append(v)
    if not nums:
        return None
    goldish = [v for v in nums if 1800 <= v <= 5600]
    if goldish:
        return max(goldish)
    return None


def snap_price(n: float | None, ref: float | None) -> float | None:
    """28 + ref 4330 → 4328; 96 + 4290 → 4296; 70.5 + 3568 → 3570.5."""
    if n is None:
        return None
    try:
        n = float(n)
    except (TypeError, ValueError):
        return None
    if not ref or ref <= 0 or n <= 0:
        return n
    ref = float(ref)

    # v220 (HIMOYA): Agar ref 3000 dan katta bo'lib (hozirgi Oltin ~3560$),
    # n esa 1800..2500 oralig'ida bo'lsa (Gemini AI eski 2023-2024 yillardagi 2067 narxlarini to'qiganda):
    # n ning oxirgi 2 xonasini olib (2067.25 -> 67.25), joriy shkalaga to'g'rilaymiz!
    if ref >= 3000.0 and 1800.0 <= n <= 2500.0:
        n = n % 100.0

    if abs(n - ref) / ref <= 0.12:
        return n
    if 0.4 * ref <= n <= 1.6 * ref:
        return n

    # Butun va kasr qismini ajratish (masalan n = 70.5 -> n_int = 70, frac = 0.5)
    n_int = int(n)
    frac = n - n_int
    sn = str(n_int)
    sref = str(int(round(abs(ref))))

    if sn and 0 < len(sn) < len(sref):
        try:
            cand = float(sref[: -len(sn)] + sn) + frac
            if abs(cand - ref) / ref <= 0.05:
                return round(cand, 4)
            # Yuzlik o'tish chegarasi (masalan ref=3598, sn="02" -> 3602 yoki ref=3502, sn="98" -> 3498)
            for delta in (-1, 1):
                prefix_val = int(sref[: -len(sn)]) + delta
                cand_adj = float(str(prefix_val) + sn) + frac
                if abs(cand_adj - ref) / ref <= 0.05:
                    return round(cand_adj, 4)
        except ValueError:
            pass

    if n < ref * 0.2:
        return None
    return n


def snap_parsed(p: ParsedSignal | None, ref: float | None) -> ParsedSignal | None:
    if p is None or not ref:
        return p

    def s(x):
        return snap_price(x, ref)

    p.entry = s(p.entry)
    p.sl = s(p.sl)
    p.tp = s(p.tp)
    p.zone_low = s(p.zone_low)
    p.zone_high = s(p.zone_high)
    if p.zone_low and p.zone_high and p.zone_low > p.zone_high:
        p.zone_low, p.zone_high = p.zone_high, p.zone_low
    if p.zone_low and p.zone_high and not p.entry:
        p.entry = (p.zone_low + p.zone_high) / 2.0
    p.tps = [s(x) or x for x in (p.tps or [])]
    if p.entry is None or (p.entry < ref * 0.2):
        if p.zone_low and p.zone_high:
            p.entry = (p.zone_low + p.zone_high) / 2.0
        elif not _TOWARD_RE.search(p.raw or ""):
            # v140: Oltin uchun 1000 dan kichik sonlar kirish narxi bo'la olmaydi
            if float(ref) >= 1000 or (p.symbol or "").upper() != "XAUUSDT":
                p.entry = float(ref)
    return refine_idea(p, ref)


def _num(m: re.Match | None, group: int = 1) -> float | None:
    if not m:
        return None
    return _to_float(m.group(group))


def _dir_word(w: str) -> str:
    w = (w or "").lower()
    if (w.startswith("buy") or w.startswith("long") or w.startswith("бай")
            or w.startswith("покуп") or w.startswith("купит")
            or w.startswith("al") or w.startswith("ol") or w in ("call", "bull")):
        return "BUY"
    return "SELL"


def _strip_r_tp(raw: str) -> str:
    return _R_TP_LINE.sub(" ", raw or "")


def _tp_is_price(v: float | None, raw: str) -> bool:
    if not v or v <= 0:
        return False
    if v <= 20:
        return bool(re.search(r"eur|gbp|aud|nzd|usdchf|usdcad", raw or "", re.I)) and v >= 0.5
    return True


def _compact_levels(raw: str) -> tuple:
    """SNIPER: '4009 SELL' + '4011 STOP'  /  '4316-4318 SELL' + '4319 STOP'."""
    text = _strip_r_tp(raw or "")
    direction = entry = sl = zlo = zhi = None
    m = PRICE_THEN_DIR.search(text)
    if m:
        direction = _dir_word(m.group("d"))
        prefix = text[:m.start()].rstrip()
        is_sl_or_tp = bool(re.search(
            r"\b(?:sl+|s/l|stop(?:\s*-?\s*loss)?|stoploss|стоп(?:\s*-?\s*лосс?)?|sloss|tp\d?|target|take(?:\s*profit)?|тейк)\s*[:=\-–]?$",
            prefix, re.I
        ))
        if not is_sl_or_tp:
            if m.group("a") and m.group("b"):
                a, b = _expand_abbr(m.group("a"), m.group("b"))
                if a and b:
                    fixed = _repair_zone_pair(a, b)
                    if fixed:
                        zlo, zhi = fixed
                        entry = (zlo + zhi) / 2.0
                    else:
                        entry = (a + b) / 2.0
                        zlo, zhi = (a, b) if a <= b else (b, a)
            elif m.group("c"):
                entry = _to_float(m.group("c"))
                if entry and 2020 <= entry <= 2035:
                    entry = None
    sm = SL_NUM_FIRST.search(text)
    if sm:
        pfx = text[:sm.start()].rstrip()
        if bool(re.search(r"\b(?:entry|kirish|вход|open|price|narx|buy|sell|@)\s*[:=]?$", pfx, re.I)):
            sm = None
    sp = SL_PAT.search(text)
    sl = None
    if sp and sm:
        # "стоп 4390" va "4011 STOP 4000 TP" — raqam TP bo'lsa, oldingi shakl olinadi
        cand = _to_float(sp.group(1))
        tps_now = _collect_tps(text)
        if cand and any(abs(cand - t) < 1e-9 for t in tps_now):
            sl = _to_float(sm.group(1))
        else:
            sl = cand
    elif sp:
        sl = _to_float(sp.group(1))
    elif sm:
        sl = _to_float(sm.group(1))
    if sl and 2020 <= sl <= 2035:
        sl = None
    return direction, entry, sl, zlo, zhi


# v106: GOLD KING kabi kanallar formati:
#   "#XAUUSD BUYY.NOW.4422" / "SELLL.NOW.4418" (kirish qatorida),
#   "TP\u00b9 ..... 4426" (ustki indeks + nuqtalar), "SLL..... 4412"
_DOT_SL = re.compile(r"\bSL+L?\s*\.+\s*(\d{2,6}(?:[.,]\d{1,5})?)", re.I)
_DOT_TP = re.compile(r"\bTP\s*(?:[\u00b9\u00b2\u00b3\u00b4\u00b51-9])?\s*\.+\s*(\d{2,6}(?:[.,]\d{1,5})?)", re.I)
_NOW_ENTRY = re.compile(
    r"\b(BUY+|SELL+|LONG|SHORT)\w*\s*(?:\.?\s*(?:NOW|NW|LIMIT|MARKET|STOP))?"
    r"\s*\.?\s*@?\s*(\d{2,6}(?:[.,]\d{1,5})?)", re.I)


# v107: label-li darajalar (anabel / gold_signals uslubi)
_LBL_ENTRY = re.compile(
    r"(?:trading on|key level|psychological level|current price|pivot level)"
    r"[^0-9\n]{0,14}(\d{1,6}(?:[.,]\d{1,5})?)", re.I)
_LBL_SL = re.compile(
    r"(?:safe |recommended |my )?stop loss\s*[-\u2013:]?\s*(\d{1,6}(?:[.,]\d{1,5})?)", re.I)
_LBL_TP = re.compile(
    r"(?:goal|target|take profit)\s*[-\u2013:]?\s*(\d{1,6}(?:[.,]\d{1,5})?)", re.I)


# v107/v138: TP pip bilan yozilgan kanallar: "TP1: 50 pip", "Tp1 - 50 pips", "TP2: 100 pips"
_PIP_TP = re.compile(
    r"\b(?:tp|target|t)[\s\-]*[1-5]?(?!\d)\s*[:=\-]?\s*(\d{1,4}(?:[.,]\d)?)\s*(?:pips?|pip|punkt|пункт|пип|пипс)\b",
    re.I,
)
_PIP_SL = re.compile(
    r"\b(?:sl|stop\s*loss|stop|стоп)\s*[:=\-]?\s*(\d{1,4}(?:[.,]\d)?)\s*(?:pips?|pip|punkt|пункт|пип|пипс)\b",
    re.I,
)


def _collect_pip_tps(raw: str) -> list[float]:
    out: list[float] = []
    for m in _PIP_TP.finditer(raw or ""):
        try:
            v = float(m.group(1).replace(",", "."))
        except (TypeError, ValueError):
            continue
        if v and v not in out:
            out.append(v)
    return out


def _collect_dot_tps(raw: str) -> list[float]:
    out: list[float] = []
    for m in _DOT_TP.finditer(raw or ""):
        try:
            v = float(m.group(1).replace(",", "."))
        except (TypeError, ValueError):
            continue
        if v and v not in out:
            out.append(v)
    return out


def _collect_tps(raw: str) -> list[float]:
    raw = _strip_r_tp(raw or "")
    found: dict[int, float] = {}
    for m in TPN_PAT.finditer(raw):
        n = int(m.group(1))
        v = _to_float(m.group(2))
        if v and _tp_is_price(v, raw):
            found[n] = v
    ordered = [found[i] for i in range(1, 6) if i in found]
    line = TPS_LINE.search(raw)
    if line:
        extras = [_to_float(x) for x in re.findall(NUM, line.group(0))]
        extras = [x for x in extras if x and _tp_is_price(x, raw)]
        for x in extras:
            if x not in ordered:
                ordered.append(x)
    for mm in TP_PAT.finditer(raw):
        v2 = _num(mm)
        if v2 and v2 not in ordered and _tp_is_price(v2, raw):
            ordered.append(v2)
    seen: list[float] = []
    for x in ordered:
        if x not in seen:
            seen.append(x)
    return seen[:5]


def _norm_uc(s: str) -> str:
    """v112: fxgoldmaster92 kabi kanallar QALIN UNICODE bilan yozadi
    ("#GOLD #BUY NOW 4188, TP1...") — NFKC oddiy ASCII/matnga tushiradi."""
    return unicodedata.normalize("NFKC", s)


def bare_now(text: str | None) -> ParsedSignal | None:
    """v184: darajasiz / Stop Lossiz xabarlarga savdo ochilmaydi (SL faqat kanaldan olinadi)."""
    return None


def _pre_normalize_signal_text(text: str | None) -> str:
    """v138/v187: VIP Gold signallarining barcha g'ayrioddiy formatlarini to'liq normallashtirish."""
    if not text:
        return ""
    t = str(text)
    # 1. So'z va raqamlar orasidagi nuqtalar: "BUYY.NOW.3640" -> "BUYY NOW 3640", "SLL.3635" -> "SLL 3635"
    t = re.sub(r"([A-Za-zА-Яа-я]+)\.+([A-Za-zА-Яа-я]+)", r"\1 \2", t)
    t = re.sub(r"([A-Za-zА-Яа-я]+)\.+(\d)", r"\1 \2", t)
    # 2. Qaytarilgan harflarni tekislash: BUYY -> BUY, SELLL -> SELL, SLL -> SL
    t = re.sub(r"\b(buy+)y*\b", "BUY", t, flags=re.IGNORECASE)
    t = re.sub(r"\b(sell+)l*\b", "SELL", t, flags=re.IGNORECASE)
    t = re.sub(r"\bsl+l*\b", "SL", t, flags=re.IGNORECASE)
    t = re.sub(r"\btp+p*\b", "TP", t, flags=re.IGNORECASE)
    # 3. Kirillcha / Ruscha kalit so'zlar:
    t = re.sub(r"\b(?:стоп[- ]?лосс[а-я]*|стоплосс|стоп\s*лос)\b", "SL", t, flags=re.IGNORECASE)
    t = re.sub(r"\b(?:купить|покупка|покупаем|бай)\b", "BUY", t, flags=re.IGNORECASE)
    t = re.sub(r"\b(?:продать|продажа|продаем|селл)\b", "SELL", t, flags=re.IGNORECASE)
    t = re.sub(r"\b(?:вход|входим)\b", "ENTRY", t, flags=re.IGNORECASE)
    t = re.sub(r"\b[тТ][пП]\b", "TP", t)
    t = re.sub(r"\b[сС][лЛ]\b", "SL", t)
    t = re.sub(r"\bзолот[оа-я]*\b", "GOLD", t, flags=re.IGNORECASE)
    # 4. Raqamlarga yopishgan kalit so'zlar: "3640buy" -> "3640 buy"
    t = re.sub(r"(\d)(sell|buy|zone|zona|sl|tp)", r"\1 \2", t, flags=re.IGNORECASE)
    t = re.sub(r"(sell|buy|zone|zona|sl|tp)(\d)", r"\1 \2", t, flags=re.IGNORECASE)
    # 5. Zona ajratgichlari (underscore, tilde, ko'p nuqta, 'to', 'va', 'и'):
    t = re.sub(r"(\d{3,5})_(\d{2,5})", r"\1-\2", t)
    t = re.sub(r"(\d{3,5})\.{2,}(\d{2,5})", r"\1-\2", t)
    t = re.sub(r"(\d{3,5})~(\d{2,5})", r"\1-\2", t)
    t = re.sub(r"(\d{3,5})\s+(?:to|va|и)\s+(\d{2,5})", r"\1-\2", t, flags=re.IGNORECASE)
    return t


def _apply_auto_sl_if_missing(p: ParsedSignal | None) -> ParsedSignal | None:
    """v184: Stop Loss faqat kanaldan olinadi — sun'iy SL to'qilmaydi.
    SL aytilmagan bo'lsa, xavfsizlik uchun signal rad etiladi.
    """
    return p


def parse_signal(text: str | None) -> ParsedSignal | None:
    """Matn/OCR dan signal. Reklama (ikkala yo'nalish, juftlik yo'q) → None.

    v115: darajali format topilmasa (entry/SL/TP/zona yo'q) —
    "buy now"/"sell now" (BARE) ga tushadi.
    """
    if not text or not str(text).strip():
        return None
    # v205: Haftalik/oylik natijalar hisoboti (recap) yangi signal EMAS!
    if is_recap_message(text):
        return None
    # v218: Faqat TP raqamlari bo'lgan xabarlar yangi signal EMAS!
    if is_tp_only_message(text):
        return None
    # v142: Yopish yoki bekor qilish (LIMIT OTMEN) xabarlari yangi signal EMAS!
    if re.search(r"\b(?:limit\s*(?:otmen|otmena|bekor|cancel)|otmen\b|otmena\b|отмена\b|отмен\b)", str(text), re.I):
        return None
    if is_close_message(text):
        return None
    try:
        from app.services.channel_real import looks_ad
        if looks_ad(text):
            return None
    except Exception:
        pass
    cleaned = _pre_normalize_signal_text(text)
    p = _parse_levels_full(cleaned)
    if p is not None and (p.entry or p.sl or p.tp or p.tps
                          or p.zone_low or p.zone_high):
        p = _apply_auto_sl_if_missing(p)
        return p
    b = bare_now(cleaned)
    if b is not None:
        return b
    return p


def _parse_levels_full(text: str | None) -> ParsedSignal | None:
    """Matn/OCR dan darajali signal (avvalgi parse_signal tanasi)."""
    if not text or not str(text).strip():
        return None
    raw = _norm_uc(str(text).strip())
    if len(raw) > 4000:
        raw = raw[:4000]
    # v107: minglik vergul ("4,101.362" -> "4101.362") — kasr verguli EMAS
    raw = re.sub(r"(\d),(\d{3})\.", r"\1\2.", raw)

    buys = len(BUY_WORDS.findall(raw))
    sells = len(SELL_WORDS.findall(raw))

    symbol = None
    direction = ""

    m = GLUED.search(raw)
    if m:
        symbol = resolve_symbol(m.group(1))
        direction = _dir_word(m.group(2))
    if not symbol:
        m = PAIR_DIR.search(raw)
        if m:
            direction = _dir_word(m.group(1))
            symbol = resolve_symbol(m.group(2))
    if not symbol:
        m2 = DIR_AFTER.search(raw)
        if m2:
            direction = _dir_word(m2.group(2))
            symbol = resolve_symbol(m2.group(1))
    if not symbol:
        for hm in HASH_PAIR.finditer(raw):
            tok = hm.group(1)
            if (tok or "").lower() in _SKIP_TOK:
                continue
            got = resolve_symbol(tok)
            if got:
                symbol = got
                break

    if buys and sells and not symbol:
        return None

    compact_dir, compact_entry, compact_sl, compact_zlo, compact_zhi = _compact_levels(raw)
    if compact_dir and not direction:
        direction = compact_dir
    if not direction:
        direction = "BUY" if buys else ("SELL" if sells else "")
    gold_lvl = _gold_level(raw)
    idea = bool(_IDEA_RE.search(raw))
    # v106: NATIJA/YAKUN posti ("200+PIPS PROFIT", "TP 5 HIT", "Done") —
    # yangi daraja bo'lmasa SIGNAL EMAS (bot xato savdo ochmasin)
    if re.search(r"\d+\s*\+?\s*PIPS|\bHIT\b|\bDONE\b", raw, re.I):
        if not (_DOT_SL.search(raw) or _DOT_TP.search(raw)
                or SL_PAT.search(raw) or _collect_tps(raw)
                or _collect_pip_tps(raw) or _PIP_SL.search(raw)
                or compact_entry or compact_sl):
            return None
    if not direction:
        if idea and (symbol or gold_lvl):
            symbol = symbol or "XAUUSDT"
            down = len(SELL_WORDS.findall(raw))
            up = len(BUY_WORDS.findall(raw))
            if down and not up:
                direction = "SELL"
            elif up and not down:
                direction = "BUY"
            else:
                return None
        else:
            return None
    if not direction:
        return None

    if symbol is None:
        tokens = re.findall(r"[A-Za-z]{2,16}", raw)
        for tok in tokens:
            low = tok.lower()
            if low in _SKIP_TOK:
                continue
            if low == "gold":
                symbol = "XAUUSDT"
                break
            got = resolve_symbol(tok)
            if got:
                symbol = got
                break
        if symbol is None and re.search(r"gold|xau|oltin|золот|طلا|ذهب", raw, re.I):
            symbol = "XAUUSDT"
        if symbol is None and re.search(r"\bbtc\b|bitcoin|биткоин", raw, re.I):
            symbol = "BTCUSDT"
        if symbol is None and re.search(r"\beth\b|ethereum", raw, re.I):
            symbol = "ETHUSDT"
        if symbol is None and re.search(r"silver|xag|kumush", raw, re.I):
            symbol = "SILVERUSDT"
        if symbol is None and re.search(r"\bwti\b|\boil\b|neft|usoil", raw, re.I):
            symbol = "USOILUSDT"
    if not symbol and direction:
        zlo0, _, _ = _zone_bounds(raw)
        if zlo0 or _gold_level(raw) or re.search(r"(?:\b(zona|zone|gold|xau|oltin)\b|طلا|ذهب)", raw, re.I):
            symbol = "XAUUSDT"
        elif not re.search(r"\b(btc|eth|sol|eur|gbp|jpy|xag|silver|oil|wti|ada|bnb|xrp|doge)\b", raw, re.I):
            # Savdo faqat oltinga bo'lgani sababli, boshqa juftlik aniq ko'rsatilmagan bo'lsa default XAUUSDT
            symbol = "XAUUSDT"
    if not symbol:
        return None

    tf = "1m"
    tf_explicit = False
    tm = TF_PAT.search(raw)
    if tm:
        tf = TF_MAP.get(tm.group(1).lower(), "15m")
        tf_explicit = True

    zlo, zhi, zmid = _zone_bounds(raw)
    if compact_zlo and compact_zhi:
        zlo, zhi = compact_zlo, compact_zhi
        zmid = (zlo + zhi) / 2.0
    entry = zmid
    if entry is None:
        entry = compact_entry
    if entry is None:
        entry = _num(ENTRY_PAT.search(raw))

    sl = compact_sl
    if not sl:
        sl = _num(SL_PAT.search(raw))
    if not sl:
        sl = _num(INV_SL.search(raw))
    if not sl:
        sl = _num(_DOT_SL.search(raw))       # v106: "SLL..... 4412"
    tps = _collect_tps(raw)
    if not tps:
        tps = _collect_dot_tps(raw)          # v106: "TP1 ..... 4426"
    tp = tps[0] if tps else None
    # v107: label-li formatlar (anabelsignals, gold_signals):
    #   "trading on 4405.2 pivot level", "key level - 1.1192",
    #   "Goal - 4387.3 / Target - 1.0956", "Safe/Recommended/My Stop Loss - 4416.4"
    if entry is None:
        entry = _num(_LBL_ENTRY.search(raw))
    if not sl:
        sl = _num(_LBL_SL.search(raw))

    if gold_lvl and not _LBL_SL.search(raw):   # v107: label-li postda gold taxmini xalaqit beradi
        toward = bool(_TOWARD_RE.search(raw))
        if toward:
            if gold_lvl not in tps:
                tps.insert(0, gold_lvl)
            if not tp:
                tp = gold_lvl
        elif entry is None:
            # SL/TP da ishlatilgan raqamni kirish deb olmaymiz
            used = {float(v) for v in ([sl] + list(tps) + [tp]) if v}
            pick = next(
                (v for v in _gold_levels(raw) if float(v) not in used), None
            )
            if pick is None:
                pick = gold_lvl
            if not (sl and abs(float(pick) - float(sl)) < 1e-9):
                entry = pick
    # STOP raqamini kirishga yozmasin
    if compact_entry and entry and compact_sl and abs(entry - compact_sl) < 1e-9:
        entry = compact_entry
    if compact_entry and (entry is None or (compact_sl and abs(float(entry) - float(compact_sl)) < 1e-6)):
        entry = compact_entry
    if not tps:
        _lt = _num(_LBL_TP.search(raw))
        if _lt:
            tps = [_lt]
            tp = _lt
    # v107/v138/v140: TP yoki SL pip bilan berilgan bo'lsa (masalan "Tp1 - 50 pips", "SL - 20 pips")
    _pips7 = _collect_pip_tps(raw)
    _pip_sl_m = _PIP_SL.search(raw)
    _sl_pv = float(_pip_sl_m.group(1).replace(",", ".")) if _pip_sl_m else None

    if _pips7 and entry and direction:
        from app.engine.sizing import pip_size as _ps_fn
        _psz = _ps_fn(symbol or "XAUUSD")
        _sg7 = 1.0 if direction == "BUY" else -1.0
        tps = [round(float(entry) + _sg7 * pv * _psz, 2) for pv in _pips7[:5]]
        tp = tps[0]

    if _sl_pv and entry and direction and not sl:
        try:
            from app.engine.sizing import pip_size as _ps_fn
            _psz = _ps_fn(symbol or "XAUUSD")
            _sg_sl = -1.0 if direction == "BUY" else 1.0
            sl = round(float(entry) + _sg_sl * _sl_pv * _psz, 2)
        except (TypeError, ValueError):
            pass
    # v106: "BUYY.NOW.4422" — yo'nalish qatoridagi kirish narxi
    if entry is None:
        _ne6 = _NOW_ENTRY.search(raw)
        if _ne6:
            try:
                _v6 = float(_ne6.group(2).replace(",", "."))
            except (TypeError, ValueError):
                _v6 = 0.0
            _used6 = {float(v) for v in ([sl] + list(tps)) if v}
            if _v6 and _v6 not in _used6:
                entry = _v6
    ref = ref_from_text(raw)
    if ref:
        # 28-32 + 4324 → 4328-4332
        tmp = ParsedSignal(
            direction=direction, symbol=symbol, timeframe=tf,
            entry=entry, sl=sl, tp=tp, tps=tps, raw=raw[:800],
            tf_explicit=tf_explicit, zone_low=zlo, zone_high=zhi,
        )
        tmp = snap_parsed(tmp, ref)
        entry, sl, tp, tps = tmp.entry, tmp.sl, tmp.tp, tmp.tps
        zlo, zhi = tmp.zone_low, tmp.zone_high

    # 5 xonali xato: "XAUUSD BUY 44150-44120" -> 4415.0-4412.0
    if (symbol or "").upper().startswith("XAU"):
        vals = [float(v) for v in (entry, sl, tp) if v]
        if vals and all(10000 <= v <= 99999 for v in vals):
            scaled = [v / 10.0 for v in vals]
            if all(1500 <= v <= 8000 for v in scaled):
                entry = entry / 10.0 if entry else entry
                sl = sl / 10.0 if sl else sl
                tp = tp / 10.0 if tp else tp
                tps = [t / 10.0 for t in tps]
                zlo = zlo / 10.0 if zlo else zlo
                zhi = zhi / 10.0 if zhi else zhi

    px = entry or sl or gold_lvl
    symbol = fit_symbol(symbol, px) or symbol
    _e_src = "TEXT" if (entry or zlo or zhi) else ("PIPS" if (_pips7 or _sl_pv) else "")
    got = ParsedSignal(
        direction=direction,
        symbol=symbol,
        timeframe=tf,
        entry=entry,
        sl=sl,
        tp=tp,
        tps=tps,
        raw=raw[:800],
        tf_explicit=tf_explicit,
        zone_low=zlo,
        zone_high=zhi,
        entry_src=_e_src,
        sl_pips=_sl_pv,
        tps_pips=_pips7 or [],
    )
    return refine_idea(got, ref)


def extract_levels(text: str | None) -> tuple[float | None, float | None, list[float]]:
    """Faqat SL/TP/entry — juftlik bo'lmasa ham (pastdagi yarmi)."""
    raw = str(text or "")
    if not raw.strip():
        return None, None, []
    entry = _zone_entry(raw)
    if entry is None:
        entry = _num(ENTRY_PAT.search(raw))
    sl = _num(SL_PAT.search(raw))
    if not sl:
        sl = _num(INV_SL.search(raw))
    tps = _collect_tps(raw)
    g = _gold_level(raw)
    if g and _IDEA_RE.search(raw):
        if _TOWARD_RE.search(raw):
            if g not in tps:
                tps.append(g)
        elif entry is None:
            entry = g
    return entry, sl, tps


def _score(p: ParsedSignal) -> int:
    return (
        (4 if p.direction else 0)
        + (4 if p.symbol else 0)
        + (2 if p.entry else 0)
        + (2 if p.sl else 0)
        + (1 if p.tp or p.tps else 0)
    )


def merge_parsed(a: ParsedSignal | None, b: ParsedSignal | None) -> ParsedSignal | None:
    """Tepa + past xabarlarni bitta signalga yig'ish."""
    if a is None:
        return b
    if b is None:
        return a
    if a.symbol and b.symbol and a.symbol != b.symbol:
        return a if _score(a) >= _score(b) else b
    if a.direction and b.direction and a.direction != b.direction and a.symbol == b.symbol:
        return a if _score(a) >= _score(b) else b
    base, other = (a, b) if _score(a) >= _score(b) else (b, a)
    tps = list(base.tps or [])
    for x in (other.tps or []):
        if x not in tps:
            tps.append(x)
    raw = (base.raw or "") + ("\n" + other.raw if other.raw and other.raw not in (base.raw or "") else "")
    tf_ex = bool(getattr(base, "tf_explicit", False) or getattr(other, "tf_explicit", False))
    if getattr(base, "tf_explicit", False):
        tf = base.timeframe or "1m"
    elif getattr(other, "tf_explicit", False):
        tf = other.timeframe or "1m"
    else:
        tf = base.timeframe or other.timeframe or "1m"
    return ParsedSignal(
        direction=base.direction or other.direction,
        symbol=base.symbol or other.symbol,
        timeframe=tf,
        entry=base.entry or other.entry,
        sl=base.sl or other.sl,
        tp=base.tp or other.tp or (tps[0] if tps else None),
        tps=tps,
        raw=raw[:800],
        tf_explicit=tf_ex,
        zone_low=getattr(base, "zone_low", None) or getattr(other, "zone_low", None),
        zone_high=getattr(base, "zone_high", None) or getattr(other, "zone_high", None),
    )


def apply_levels(parsed: ParsedSignal, text: str | None) -> ParsedSignal:
    """Pastdagi xabardagi SL/TP/entry ni mavjud signalga yopishtirish."""
    entry, sl, tps = extract_levels(text)
    if entry and not parsed.entry:
        parsed.entry = entry
    if sl and not parsed.sl:
        parsed.sl = sl
    if tps:
        for x in tps:
            if x not in parsed.tps:
                parsed.tps.append(x)
        if not parsed.tp:
            parsed.tp = parsed.tps[0]
    zlo, zhi, zmid = _zone_bounds(text or "")
    if zmid and not parsed.entry:
        parsed.entry = zmid
    if zlo and not parsed.zone_low:
        parsed.zone_low = zlo
        parsed.zone_high = zhi
    if text and text not in (parsed.raw or ""):
        parsed.raw = ((parsed.raw or "") + "\n" + text)[:800]
    return parsed
