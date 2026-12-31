"""v136: LOTLAR VA SAVDO QISMLARI (PARTIAL TP + RUNNER) SOZLAMALARI.

Foydalanuvchi talabi (v136):
Bitim 2 qismga (Lot 1 va Lot 2) bo'linadi:
1-QISM (Qisman yopiladigan / Partial TP):
    - p1_count: nechta lot ochiladi (masalan 2 ta)
    - p1_lot:   har bir lot hajmi (masalan 0.01 lot)
    - p1_pips:  necha pipda yopiladi (masalan +50 pip)
    Narx +50 pip yurishi bilan 1-qism darhol yopiladi va naqd foyda (+$10.00) qulflanadi!

2-QISM (Oxirgi TP gacha kutuvchi / Runner):
    - p2_count: nechta lot ochiladi (masalan 2 ta)
    - p2_lot:   har bir lot hajmi (masalan 0.01 lot)
    - be_enabled: 1-qism yopilishi bilan 2-qismning stopi kirish narxiga (0.00$) suriladi!
    - Yopilishi: Kanal yoki bot TP ga yetganda to'liq foyda bilan yopiladi.

Barcha parametrlar admin tomonidan sozlamalar menyusi orqali boshqariladi.
"""
from __future__ import annotations

from app.core.logging import get_logger

logger = get_logger(__name__)

LOT_CHOICES: tuple[float, ...] = (0.01, 0.02, 0.03, 0.05, 0.10, 0.20, 0.50, 1.00)
COUNT_CHOICES: tuple[int, ...] = (1, 2, 3, 4, 5)
PIP_CHOICES: tuple[float, ...] = (20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 100.0)

DEFAULT_LOT = 0.01
DEFAULT_P1_COUNT = 1
DEFAULT_P1_LOT = 0.01
DEFAULT_P1_PIPS = 30.0
DEFAULT_P2_COUNT = 1
DEFAULT_P2_LOT = 0.01
DEFAULT_P2_PIPS = 50.0
DEFAULT_BE_ENABLED = True

CONTRACT_OZ = 100.0          # 1 lot XAUUSD = 100 untsiya

K_BASE = "paper_lot"
K_P1_COUNT = "part1_count"
K_P1_LOT = "part1_lot"
K_P1_PIPS = "part1_pips"
K_P2_COUNT = "part2_count"
K_P2_LOT = "part2_lot"
K_P2_PIPS = "part2_pips"
K_BE_ENABLED = "part_be_enabled"

_CACHE: dict[str, any] = {}


def key_for(base_key: str, uid: int | None = None) -> str:
    return base_key if uid in (None, 0) else f"{base_key}:{int(uid)}"


def clean(lot) -> float:
    """Qiymatni ruxsat etilgan ro'yxatga keltiradi (0.01 .. 1.00)."""
    try:
        s = str(lot).replace("lot", "").replace("📦", "").replace(",", ".").strip()
        x = round(float(s), 2)
        if x <= 0:
            return DEFAULT_LOT
        for c in LOT_CHOICES:
            if abs(x - c) < 0.005:
                return c
        return min(1.00, max(0.01, x))
    except (TypeError, ValueError):
        return DEFAULT_LOT


def clean_count(val, default: int = 1) -> int:
    try:
        s = str(val).replace("ta", "").replace("lot", "").replace("🔢", "").strip()
        x = int(float(s))
        if 1 <= x <= 10:
            return x
    except (TypeError, ValueError):
        pass
    return default


def clean_pips(val, default: float = 50.0) -> float:
    try:
        s = str(val).replace("+", "").replace("pip", "").replace("📏", "").replace(",", ".").strip()
        x = round(float(s), 1)
        if 5.0 <= x <= 500.0:
            return x
    except (TypeError, ValueError):
        pass
    return default


def default_lot() -> float:
    try:
        from app.core.config import get_settings
        v = getattr(get_settings(), "default_lot", None)
        return clean(v) if v else DEFAULT_LOT
    except Exception:  # noqa: BLE001
        return DEFAULT_LOT


def default_config() -> dict:
    d_lot = default_lot()
    return {
        "p1_count": DEFAULT_P1_COUNT,
        "p1_lot": d_lot,
        "p1_pips": DEFAULT_P1_PIPS,
        "p2_count": DEFAULT_P2_COUNT,
        "p2_lot": d_lot,
        "p2_pips": DEFAULT_P2_PIPS,
        "be_enabled": DEFAULT_BE_ENABLED,
    }


def cached_parts_config(uid: int | None = None) -> dict:
    """Sinxron keshdan 2 qismli sozlamalarni oladi."""
    k_p1_c = key_for(K_P1_COUNT, uid)
    k_p1_l = key_for(K_P1_LOT, uid)
    k_p1_p = key_for(K_P1_PIPS, uid)
    k_p2_c = key_for(K_P2_COUNT, uid)
    k_p2_l = key_for(K_P2_LOT, uid)
    k_p2_p = key_for(K_P2_PIPS, uid)
    k_be = key_for(K_BE_ENABLED, uid)

    # Global fallback keys
    g_p1_c = key_for(K_P1_COUNT, None)
    g_p1_l = key_for(K_P1_LOT, None)
    g_p1_p = key_for(K_P1_PIPS, None)
    g_p2_c = key_for(K_P2_COUNT, None)
    g_p2_l = key_for(K_P2_LOT, None)
    g_p2_p = key_for(K_P2_PIPS, None)
    g_be = key_for(K_BE_ENABLED, None)
    g_old_lot = key_for(K_BASE, None)

    def _find_val(k_spec, k_glob, def_val):
        if k_spec in _CACHE and _CACHE[k_spec] is not None:
            return _CACHE[k_spec]
        if k_glob in _CACHE and _CACHE[k_glob] is not None:
            return _CACHE[k_glob]
        for ck, cv in _CACHE.items():
            if ck.startswith(k_glob + ":") and cv is not None:
                return cv
        return def_val

    fallback_lot = _CACHE.get(key_for(K_BASE, uid), _CACHE.get(g_old_lot, default_lot()))

    p1_c = _find_val(k_p1_c, g_p1_c, DEFAULT_P1_COUNT)
    p1_l = _CACHE.get(k_p1_l, _CACHE.get(g_p1_l, fallback_lot))
    p1_p = _find_val(k_p1_p, g_p1_p, DEFAULT_P1_PIPS)
    p2_c = _find_val(k_p2_c, g_p2_c, DEFAULT_P2_COUNT)
    p2_l = _CACHE.get(k_p2_l, _CACHE.get(g_p2_l, fallback_lot))
    p2_p = _find_val(k_p2_p, g_p2_p, DEFAULT_P2_PIPS)
    be = _CACHE.get(k_be, _CACHE.get(g_be, DEFAULT_BE_ENABLED))

    return {
        "p1_count": clean_count(p1_c, DEFAULT_P1_COUNT),
        "p1_lot": clean(p1_l),
        "p1_pips": clean_pips(p1_p, DEFAULT_P1_PIPS),
        "p2_count": clean_count(p2_c, DEFAULT_P2_COUNT),
        "p2_lot": clean(p2_l),
        "p2_pips": clean_pips(p2_p, DEFAULT_P2_PIPS),
        "be_enabled": bool(be),
    }


def cached(uid: int | None = None) -> float:
    """Eski kodlar uchun moslik: umumiy lot hajmi (Part 1 loti)."""
    return cached_parts_config(uid)["p1_lot"]


async def get_parts_config(session, uid: int | None = None) -> dict:
    """Bazadan 2 qismli lot sozlamalarini yuklaydi.
    Foydalanuvchi sozlamalardan necha pip qo'ygan bo'lsa, qat'iy o'sha qiymat olinadi."""
    cfg = cached_parts_config(uid)
    try:
        from sqlalchemy import select
        from app.database.models.app_setting import AppSetting

        admin_uid = 7983784061
        rows = (await session.execute(
            select(AppSetting).where(
                AppSetting.key.like("part%") | AppSetting.key.like("paper_lot%")
            )
        )).scalars().all()
        db_map = {r.key: r.value for r in rows}

        def pick(base_k, clean_fn, default_val):
            # 1. Agar uid berilgan bo'lsa, uning shaxsiy kalitini tekshirish
            if uid is not None:
                k_spec = key_for(base_k, uid)
                val_spec = db_map.get(k_spec)
                if val_spec is not None and str(val_spec).strip() != "":
                    res = clean_fn(val_spec)
                    _CACHE[k_spec] = res
                    return res

            # 2. Foydalanuvchi/admin saqlagan shaxsiy kalitlarni qidirish (part1_pips:...)
            for dk, dv in db_map.items():
                if dk.startswith(base_k + ":") and dv is not None and str(dv).strip() != "":
                    res = clean_fn(dv)
                    _CACHE[base_k] = res
                    return res

            # 3. Global kalitni tekshirish
            val = db_map.get(base_k)
            if val is not None and str(val).strip() != "":
                res = clean_fn(val)
                _CACHE[base_k] = res
                return res

            return default_val

        fallback_lot = clean(db_map.get(key_for(K_BASE, uid)) or db_map.get(key_for(K_BASE, None)) or db_map.get(key_for(K_BASE, admin_uid)) or default_lot())

        cfg["p1_count"] = pick(K_P1_COUNT, clean_count, DEFAULT_P1_COUNT)
        cfg["p1_lot"] = pick(K_P1_LOT, clean, fallback_lot)
        cfg["p1_pips"] = pick(K_P1_PIPS, clean_pips, DEFAULT_P1_PIPS)
        cfg["p2_count"] = pick(K_P2_COUNT, clean_count, DEFAULT_P2_COUNT)
        cfg["p2_lot"] = pick(K_P2_LOT, clean, fallback_lot)
        cfg["p2_pips"] = pick(K_P2_PIPS, clean_pips, DEFAULT_P2_PIPS)

        be_val = pick(K_BE_ENABLED, lambda v: str(v).strip().lower() not in ("0", "false", "off"), DEFAULT_BE_ENABLED)
        cfg["be_enabled"] = bool(be_val)

    except Exception as exc:  # noqa: BLE001
        logger.debug("[LOT] get_parts_config: %s", exc)

    return cfg


async def get(session, uid: int | None = None) -> float:
    """Eski kodlar uchun: Part 1 lot hajmi."""
    cfg = await get_parts_config(session, uid)
    return cfg["p1_lot"]


async def set_part_param(session, uid: int | None, param_name: str, val: any) -> any:
    """Bitta parametrni saqlaydi va keshni yangilaydi."""
    k_map = {
        "p1_count": (K_P1_COUNT, clean_count),
        "p1_lot": (K_P1_LOT, clean),
        "p1_pips": (K_P1_PIPS, clean_pips),
        "p2_count": (K_P2_COUNT, clean_count),
        "p2_lot": (K_P2_LOT, clean),
        "p2_pips": (K_P2_PIPS, clean_pips),
        "be_enabled": (K_BE_ENABLED, lambda v: bool(v)),
    }
    if param_name not in k_map:
        return val

    base_k, cleaner = k_map[param_name]
    clean_val = cleaner(val)
    k = key_for(base_k, uid)

    try:
        from sqlalchemy import select
        from app.database.models.app_setting import AppSetting
        str_val = "1" if isinstance(clean_val, bool) and clean_val else ("0" if isinstance(clean_val, bool) else str(clean_val))

        # 1. User-specific key
        row = await session.scalar(select(AppSetting).where(AppSetting.key == k))
        if row is None:
            row = AppSetting(key=k, value=str_val)
            session.add(row)
        else:
            row.value = str_val
        _CACHE[k] = clean_val

        # 2. Global fallback key (tashqi va ichki menyular hamda server orderlari 100% bir xil bo'lishi uchun)
        k_glob = key_for(base_k, None)
        row_g = await session.scalar(select(AppSetting).where(AppSetting.key == k_glob))
        if row_g is None:
            row_g = AppSetting(key=k_glob, value=str_val)
            session.add(row_g)
        else:
            row_g.value = str_val
        _CACHE[k_glob] = clean_val

        # 3. Barcha part kalitlarini bir xil qiymatga sinxronlashtirish (nomutanosiblikni yo'qotish)
        all_rows = (await session.execute(
            select(AppSetting).where(AppSetting.key.like(f"{base_k}%"))
        )).scalars().all()
        for ar in all_rows:
            ar.value = str_val
            _CACHE[ar.key] = clean_val

        await session.commit()
        logger.info("[LOT] %s = %s saqlandi (va global kesh yangilandi)", k, clean_val)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[LOT] saqlash xatosi (%s): %s", k, exc)

    return clean_val


async def set_lot(session, uid: int | None, lot) -> float:
    """Eski /lot buyrug'i uchun: Part 1 va Part 2 lot hajmlarini birdek o'rnatadi."""
    v = clean(lot)
    await set_part_param(session, uid, "p1_lot", v)
    await set_part_param(session, uid, "p2_lot", v)
    k_old = key_for(K_BASE, uid)
    try:
        from sqlalchemy import select
        from app.database.models.app_setting import AppSetting
        row = await session.scalar(select(AppSetting).where(AppSetting.key == k_old))
        if row is None:
            row = AppSetting(key=k_old, value=str(v))
            session.add(row)
        else:
            row.value = str(v)
        await session.commit()
        _CACHE[k_old] = v
    except Exception:  # noqa: BLE001
        pass
    return v


async def load_all(session) -> dict:
    """Startupda barcha sozlamalarni keshga oladi."""
    out: dict[str, any] = {}
    try:
        from sqlalchemy import select
        from app.database.models.app_setting import AppSetting
        rows = (await session.execute(
            select(AppSetting).where(
                AppSetting.key.like("part%") | AppSetting.key.like("paper_lot%")
            )
        )).scalars().all()
        for r in rows:
            try:
                _CACHE[r.key] = r.value
                out[r.key] = r.value
                if ":" in r.key:
                    base_k = r.key.split(":", 1)[0]
                    if base_k not in _CACHE:
                        _CACHE[base_k] = r.value
            except Exception:  # noqa: BLE001
                continue
    except Exception as exc:  # noqa: BLE001
        logger.debug("[LOT] load_all: %s", exc)
    return out


def risk_money(lot: float, entry: float, sl: float,
               contract: float = CONTRACT_OZ) -> float:
    """SL urilsa yo'qoladigan pul ($) — jami ochilgan lotlar uchun."""
    try:
        d = abs(float(entry or 0) - float(sl or 0))
        cfg = cached_parts_config()
        tot_lots = (cfg["p1_count"] * cfg["p1_lot"]) + (cfg["p2_count"] * cfg["p2_lot"])
        return round(tot_lots * contract * d, 2)
    except Exception:  # noqa: BLE001
        return 0.0


def per_lot_risk_money(lot: float, entry: float, sl: float,
                       contract: float = CONTRACT_OZ) -> float:
    """Bitta lot uchun risk ($)."""
    try:
        d = abs(float(entry or 0) - float(sl or 0))
        return round(clean(lot) * contract * d, 2)
    except Exception:  # noqa: BLE001
        return 0.0


def summary_text(cfg: dict | None = None) -> str:
    """Admin / sozlamalar menyusi uchun to'liq tushuntirish va ko'rsatkich matni."""
    c = cfg or cached_parts_config()
    p1_c = int(c.get("p1_count", DEFAULT_P1_COUNT))
    p1_l = float(c.get("p1_lot", DEFAULT_P1_LOT))
    p1_pips = float(c.get("p1_pips", DEFAULT_P1_PIPS))
    p2_c = int(c.get("p2_count", DEFAULT_P2_COUNT))
    p2_l = float(c.get("p2_lot", DEFAULT_P2_LOT))
    p2_pips = float(c.get("p2_pips", DEFAULT_P2_PIPS))
    be = bool(c.get("be_enabled", DEFAULT_BE_ENABLED))

    tot_c = p1_c + p2_c
    tot_vol = round(p1_c * p1_l + p2_c * p2_l, 2)

    p1_profit_est = round(p1_c * p1_l * p1_pips * 10.0, 2)
    p2_profit_est = round(p2_c * p2_l * p2_pips * 10.0, 2)

    be_status = "1-qism yopilgach, Stop kirishga (0.00$) suriladi 🛡" if be else "Stop o'z joyida qoladi"

    return (
        "⚙️ <b>SAVDO QISMLARI VA TP SOZLAMALARI</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "<b>📦 1-QISM (Lot 1 / Qisman yopiladigan):</b>\n"
        f"• Soni: <b>{p1_c} ta lot</b> (har biri {p1_l:,.2f} lot)\n"
        f"• Yopilish masofasi (TP1): <b>+{p1_pips:,.0f} pip</b> (o'zimizning TP)\n"
        f"• Taxminiy naqd foyda: <b>+{p1_profit_est:,.2f}$</b> 💵\n\n"
        "<b>🎯 2-QISM (Lot 2 / Runner):</b>\n"
        f"• Soni: <b>{p2_c} ta lot</b> (har biri {p2_l:,.2f} lot)\n"
        f"• Yopilish masofasi (TP2): <b>+{p2_pips:,.0f} pip</b> (o'zimizning TP)\n"
        f"• Taxminiy naqd foyda: <b>+{p2_profit_est:,.2f}$</b> 💵\n"
        f"• Xavfsizlik: <b>{be_status}</b>\n\n"
        f"🛑 <b>Stop Loss:</b> Faqat kanal signali bo'yicha olinadi\n"
        f"📊 <b>Jami bitta signal uchun: {tot_c} ta lot ({tot_vol:,.2f} lot)</b>\n"
        "━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n"
        "<i>O'zgartirish uchun pastdagi kerakli tugmani bosing 👇</i>"
    )


def line(lot: float | None = None, entry: float = 0.0, sl: float = 0.0,
         balance: float | None = None, tp1: float = 0.0,
         tp2: float = 0.0, contract: float = CONTRACT_OZ) -> str:
    """Signal kartasi uchun yangi 2 qismli hajm matni."""
    cfg = cached_parts_config()
    p1_c = cfg["p1_count"]
    p1_l = cfg["p1_lot"]
    p1_p = cfg["p1_pips"]
    p2_c = cfg["p2_count"]
    p2_l = cfg["p2_lot"]
    p2_p = cfg.get("p2_pips", DEFAULT_P2_PIPS)
    tot_c = p1_c + p2_c
    tot_vol = round(p1_c * p1_l + p2_c * p2_l, 2)

    txt = (f"📦 <b>Hajm: {tot_c} ta lot ({tot_vol:,.2f} lot)</b>\n"
           f"   • 1-qism (Lot 1): <b>{p1_c} ta {p1_l:,.2f} lot</b> (+{p1_p:,.0f} pipda yopiladi)\n"
           f"   • 2-qism (Lot 2): <b>{p2_c} ta {p2_l:,.2f} lot</b> (+{p2_p:,.0f} pipda yopiladi)")
    return txt


def btn_label(lot: float) -> str:
    return f"📦 {clean(lot):,.2f} lot"
