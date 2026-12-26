from __future__ import annotations

import urllib.parse
import httpx
from app.core.logging import get_logger

logger = get_logger(__name__)

_WMO_DESC = {
    0: "ochiq, musaffo quyoshli",
    1: "asosan ochiq, kam bulutli",
    2: "qisman bulutli",
    3: "bulutli",
    45: "tumanli",
    48: "muzlagan tuman",
    51: "yengil shivalagan yomg'ir",
    53: "o'rtacha shivalagan yomg'ir",
    55: "kuchli shivalagan yomg'ir",
    61: "yengil yomg'ir",
    63: "yomg'ir",
    65: "kuchli yomg'ir",
    71: "yengil qor",
    73: "qor yog'moqda",
    75: "kuchli qor yog'ishi",
    77: "qor zarralari",
    80: "yomg'ir jala",
    81: "kuchli yomg'ir jala",
    82: "shiddatli jala",
    85: "yengil qor jala",
    86: "kuchli qor jala",
    95: "momaqaldiroq",
    96: "do'l aralash momaqaldiroq",
    99: "kuchli do'lli momaqaldiroq",
}


async def fetch_live_weather_for_prompt(prompt: str) -> str | None:
    """Foydalanuvchi xabaridan hudud nomini aniqlab, Open-Meteo orqali jonli ob-havo ma'lumotini olish."""
    p = (prompt or "").lower()
    weather_kws = (
        "havo", "harorat", "ob-havo", "obhavo", "gradus", "yomgir", "yomg'ir",
        "qor", "sovuq", "issiq", "shamol", "iqlim", "weather", "temperature"
    )
    if not any(k in p for k in weather_kws):
        return None

    stop_words = {
        "bugun", "erta", "ertaga", "kecha", "hozir", "vil", "viloyati", "viloyatida",
        "tumani", "tumanida", "shahri", "shahrida", "mfy", "mfyda", "qishlogi",
        "qishlogida", "hududi", "havo", "harorati", "qanday", "qanaqa", "necha",
        "gradus", "ob-havo", "obhavo", "yomgir", "yomg'ir", "qor", "boladi",
        "bo'ladi", "ayt", "aytchi", "berchi", "haqida", "ma'lumot", "qanaqa",
        "qayerda", "qayeri", "qayerida", "shu", "o'sha", "yoqda", "yoqlarda",
        "salom", "assalom", "qalesan", "nima", "gap", "kim", "qani"
    }

    raw_words = [w.strip(".,?!:;\"'()[]{}«»") for w in p.split()]
    tokens = [w for w in raw_words if len(w) > 2 and w not in stop_words]
    if not tokens:
        tokens = ["toshkent"]

    # Qo'shimchalardan tozalash: -da, -dan, -dagi, -ga, -ning
    candidates = []
    _UZB_ALIASES = {
        "fargona": "fergana",
        "farghona": "fergana",
        "surxondaryo": "termez",
        "surxon": "termez",
        "xorazm": "urganch",
        "qashqadaryo": "qashqadaryo",
    }
    for t in tokens:
        candidates.append(t)
        if t in _UZB_ALIASES:
            candidates.append(_UZB_ALIASES[t])
        for suf in ("dagi", "da", "dan", "ga", "ning", "ni", "lik"):
            if t.endswith(suf) and len(t) > len(suf) + 2:
                base = t[:-len(suf)]
                candidates.append(base)
                if base in _UZB_ALIASES:
                    candidates.append(_UZB_ALIASES[base])

    async with httpx.AsyncClient(timeout=httpx.Timeout(5.0, connect=3.0)) as cl:
        best_geo = None
        for tok in reversed(candidates):
            if tok in stop_words or len(tok) < 3:
                continue
            try:
                q = urllib.parse.quote(tok)
                geo_url = f"https://geocoding-api.open-meteo.com/v1/search?name={q}&count=5&language=uz&format=json"
                r = await cl.get(geo_url)
                if r.status_code == 200:
                    results = (r.json() or {}).get("results") or []
                    uz_res = [x for x in results if str(x.get("country_code") or "").upper() == "UZ"]
                    target = uz_res[0] if uz_res else (results[0] if results else None)
                    if target and target.get("latitude") is not None:
                        best_geo = target
                        break
            except Exception:
                continue

        if not best_geo:
            return None

        lat = best_geo.get("latitude")
        lon = best_geo.get("longitude")
        name = best_geo.get("name") or "Hudud"
        admin1 = best_geo.get("admin1") or ""

        try:
            w_url = (
                f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
                f"&current=temperature_2m,relative_humidity_2m,apparent_temperature,weather_code,wind_speed_10m"
                f"&daily=temperature_2m_max,temperature_2m_min&timezone=Asia%2FTashkent"
            )
            wr = await cl.get(w_url)
            if wr.status_code == 200:
                wd = wr.json() or {}
                curr = wd.get("current") or {}
                daily = wd.get("daily") or {}
                temp = curr.get("temperature_2m")
                app_temp = curr.get("apparent_temperature")
                hum = curr.get("relative_humidity_2m")
                wind = curr.get("wind_speed_10m")
                w_code = curr.get("weather_code", 0)
                desc = _WMO_DESC.get(w_code, "o'zgaruvchan bulutli")
                t_max = (daily.get("temperature_2m_max") or [temp])[0]
                t_min = (daily.get("temperature_2m_min") or [temp])[0]

                loc_str = f"{name}, {admin1}".strip(", ")
                return (
                    f"Jonli Meteo-Stansiya aniq ob-havo ma'lumotlari ({loc_str}):\n"
                    f"• Ayni damdagi harorat: {temp}°C (odam tanasi his qilishi: {app_temp}°C)\n"
                    f"• Havo holati: {desc}\n"
                    f"• Nisbiy namlik: {hum}%\n"
                    f"• Shamol tezligi: {wind} km/soat\n"
                    f"• Bugungi kutilma: eng past {t_min}°C, eng yuqori {t_max}°C."
                )
        except Exception as e:
            logger.debug("[WEATHER] forecast error: %s", e)

    return None
