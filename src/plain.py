"""«Простими словами»: скільки пухляку лежить, скільки нападе, чи буде сонце, і що це означає.

Пухляк = сніг, що нападав за останні 72 год, але лише після останньої відлиги чи дощу
(старіший уже злежався або взявся настом). Усі числа — середнє моделей, з розкидом, якщо моделі
не згодні.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta

from .scoring import Hourly
from .util import day_name, fmt_date, fmt_temp, mean

H = timedelta(hours=1)


def snow_between(h: Hourly, a: datetime, b: datetime) -> float:
    """Сніг (см) за (a, b], середнє 1500 і 1700 м."""
    if b <= a:
        return 0.0
    return mean([h.acc("mid", "snowfall", a, b), h.acc("top", "snowfall", a, b)]) or 0.0


def model_range(per_model: dict[str, Hourly], a: datetime, b: datetime) -> tuple[float, float] | None:
    vals = []
    for h in per_model.values():
        s = h.values("mid", "snowfall", a, b, include_start=False)
        if s and all(v is not None for v in s):
            vals.append(sum(s))
    return (min(vals), max(vals)) if len(vals) >= 2 else None


def powder_at(h: Hourly, t: datetime, cfg: dict) -> dict:
    cr = cfg["thresholds"]["crust"]
    lb = t - timedelta(hours=72)
    rain = h.rain_var()
    spoil = [tt for tt, v in h.pairs("mid", "temperature_2m", lb, t, include_start=False)
             if v is not None and v > cr["thaw_temp_c"]]
    spoil += [tt for tt, v in h.pairs("mid", rain, lb, t, include_start=False)
              if v is not None and v >= cr["rain_mm_h"]]
    last = max(spoil) if spoil else None
    start = last if last else lb
    cm = snow_between(h, start, t)
    gust = max([v for v in h.values("top", "wind_gusts_10m", start, t) if v is not None] or [0])
    return {"cm": cm, "since": start, "spoiled_at": last, "windy": gust >= 50, "gust": gust}


def cm_text(x: float) -> str:
    if x < 0.5:
        return "0"
    return f"{x:.0f}" if x >= 1.5 else "~1"


def sun_words(m: dict, ski_len: float) -> tuple[str, str]:
    s, c = m.get("sun_h"), m.get("cloud_pct")
    if s is None:
        if c is None:
            return "❔", "Про сонце даних немає"
        s = ski_len * max(0.0, 1 - c / 100)
    if s < 0.5:
        return "☁️", "Сонця не буде"
    if s < 2:
        return "🌥", "Сонця майже не буде (~1 год)"
    if s < 4.5:
        return "⛅", f"Сонце часом, ~{s:.0f} год"
    return "☀️", f"Сонячно, ~{s:.0f} год"


def wind_words(g: float | None) -> tuple[str, str]:
    if g is None:
        return "❔", "Про вітер даних немає"
    if g < 25:
        return "🍃", "Вітру майже нема"
    if g < 40:
        return "🌬", f"Вітер помірний, пориви до {g:.0f} км/год"
    if g < 60:
        return "💨", f"Сильний вітер, пориви до {g:.0f} км/год"
    return "🌪", f"Шторм, пориви до {g:.0f} км/год — витяги можуть стояти"


def temp_words(m: dict) -> str:
    lo, hi, feel = m.get("tmin_mid"), m.get("tmax_mid"), m.get("apparent_min_c")
    if hi is None:
        return "Температура невідома"
    if hi <= -1:
        t = f"Мороз {fmt_temp(lo)}…{fmt_temp(hi)}"
    elif hi <= 1:
        t = f"Біля нуля, {fmt_temp(lo)}…{fmt_temp(hi)}"
    else:
        t = f"Тепло, до {fmt_temp(hi)}"
    if feel is not None and lo is not None and feel < lo - 4:
        t += f", на вершині відчувається як {fmt_temp(feel)}"
    return t


def advice(card: dict, d: dict) -> str:
    m = d["metrics"]
    p, s = card["powder_cm"], m.get("sun_h") or 0
    g = m.get("gust_max_kmh") or 0
    parts = []
    if d.get("bluebird"):
        parts.append("💎 Ідеально: свіжий пухляк і сонце. Їхати!")
    elif g > 60:
        parts.append("Дуже сильний вітер — витяги можуть стояти, краще перечекати.")
    elif (m.get("rain_ski_mm") or 0) >= 0.5:
        parts.append("Дощ — мокро й важко, не найкращий день.")
    elif m.get("thaw"):
        parts.append("Відлига — сніг важкий і мокрий, катай зранку, поки не розкис.")
    elif card.get("fog"):
        parts.append("Хмари лежать на схилі — майже нічого не видно."
                     + (" Пухляк є, але катати наосліп: бери жовту лінзу, тримайся лісу." if p >= 5 else
                        " Краще обрати інший день."))
    elif p >= 15:
        parts.append("Багато пухляку!" + (" Але сіро — бери лінзу для поганої видимості й тримайся ближче до лісу."
                                          if s < 1.5 else " І ще сонце — кайф."))
    elif p >= 5:
        parts.append("Є свіжий пухляк, катається мʼяко." + (" Сонця не чекай." if s < 1 else ""))
    elif m.get("crust"):
        parts.append("Свіжого снігу мало, під ним наст — жорстко, поза трасами не варто.")
    else:
        parts.append("Свіжого снігу майже нема — утоптані траси." + (" Зате сонячно." if s >= 4 else ""))
    if 45 <= g <= 60:
        parts.append("На вершині сильний вітер.")
    av = card.get("avalanche") or {}
    if (av.get("official") and av.get("level", 0) >= 3) or (not av.get("official") and av.get("level", 0) >= 2):
        parts.append("Поза трасами лавинно небезпечно!")
    feel = m.get("apparent_min_c")
    if feel is not None and feel < -25:
        parts.append("Дуже холодно — вдягайся тепло.")
    return " ".join(parts)


def _avalanche(d: dict, official: dict | None) -> dict:
    off = (official or {}).get("avalanche", {}).get(d["date"])
    if off:
        return {"official": True, "level": off["level"],
                "text": f"Офіційно (ЦГМ): {off['name']} лавинна небезпека, {off['level']} рівень"}
    a = d["metrics"]["avalanche"]
    return {"official": False, "level": a["level"], "text": f"Наша груба оцінка лавин: {a['name']}"}


def build(cons: Hourly, per_model: dict[str, Hourly], days: list[dict], now: datetime, cfg: dict,
          official: dict | None) -> dict:
    sk = cfg["ski_hours"]
    ski_len = sk["end"] - sk["start"]
    nowh = now.replace(minute=0, second=0, microsecond=0)
    cards = []
    titles = ["Сьогодні", "Завтра", "Післязавтра"]
    for k, d in enumerate(days[:3]):
        dd = datetime.fromisoformat(d["date"])
        d0 = datetime.combine(dd.date(), time(0))
        s0, s1 = d0 + timedelta(hours=sk["start"]), d0 + timedelta(hours=sk["end"])
        closed = k == 0 and nowh >= s1
        if k == 0:
            pw = powder_at(cons, nowh, cfg)
            powder_label = "Пухляку лежить зараз"
            windows = [("ще сьогодні", nowh, d0 + 24 * H)]
        else:
            pw = powder_at(cons, s0, cfg)
            powder_label = "Пухляку буде зранку"
            windows = [("за ніч (до 9:00)", max(nowh, s0 - 17 * H), s0), ("вдень", s0, s1)]
        note = []
        if pw["spoiled_at"]:
            note.append(f"після відлиги/дощу ({day_name(pw['spoiled_at'].date(), True)} "
                        f"{pw['spoiled_at']:%H}:00) — під ним наст")
        else:
            note.append("нападало за 3 доби, відлиги не було")
        if pw["windy"] and pw["cm"] >= 3:
            note.append("вітер міг його ущільнити — шукай за перегинами й у лісі")
        new = []
        for label, a, b in windows:
            cm = snow_between(cons, a, b)
            rng = model_range(per_model, a, b)
            new.append({"when": label, "cm": cm_text(cm),
                        "range": f"{rng[0]:.0f}–{rng[1]:.0f}" if rng and rng[1] - rng[0] >= 2 else None})
        card = {
            "title": titles[k], "date": d["date"], "day": f"{day_name(dd.date())} {fmt_date(dd.date())}",
            "closed": closed, "powder_label": powder_label, "powder_cm": round(pw["cm"]),
            "powder_text": cm_text(pw["cm"]), "powder_note": "; ".join(note),
            "new_snow": new, "no_new_snow": all(x["cm"] == "0" for x in new),
            "sun": sun_words(d["metrics"], ski_len), "wind": wind_words(d["metrics"].get("gust_max_kmh")),
            "temp": temp_words(d["metrics"]),
            "fog": (d["metrics"].get("cloud_low_pct") or 0) > 80 and (d["metrics"].get("sun_h") or 0) < 1,
            "label": d["label"], "label_key": d["label_key"], "overall": d["overall"],
        }
        card["avalanche"] = _avalanche(d, official)
        card["advice"] = "Схили на сьогодні вже закриті — дивись на завтра." if closed else advice(card, d)
        cards.append(card)

    week = []
    for d in days:
        dd = datetime.fromisoformat(d["date"])
        s0 = datetime.combine(dd.date(), time(sk["start"]))
        pw = powder_at(cons, s0, cfg)
        sun = sun_words(d["metrics"], ski_len)
        week.append({"date": d["date"], "day": f"{day_name(dd.date(), True)} {fmt_date(dd.date())}",
                     "powder": cm_text(pw["cm"]), "new": cm_text(d["metrics"].get("snow_day_cm") or 0),
                     "sun_icon": sun[0], "sun": sun[1].split(",")[0].split(" (")[0],
                     "temp": f"{fmt_temp(d['metrics'].get('tmin_mid'))}…{fmt_temp(d['metrics'].get('tmax_mid'))}",
                     "label": d["label"], "label_key": d["label_key"], "bluebird": d.get("bluebird"),
                     "past": d.get("past_ski", False)})

    # головний рядок у шапці: сьогодні, а ввечері — вже завтра
    main = next((c for c in cards if not c["closed"]), cards[0] if cards else None)
    headline = ""
    if main:
        sun_t = main["sun"][1].split(",")[0].split(" (")[0].lower()
        headline = (f"{main['title']}: {main['powder_text']} см пухляку"
                    f"{' зранку' if main['title'] != 'Сьогодні' else ''}, {sun_t}, "
                    f"{main['temp'].split(',')[0].lower()}")
    off = official or {}
    return {
        "cards": cards, "week": week, "headline": headline,
        "snow_depth_cm": off.get("snow_depth_cm"), "snow_depth_issued": off.get("snow_depth_issued"),
        "official_cached": bool(off.get("from_cache")), "events": off.get("events", []),
        "official_url": off.get("source"),
    }
