"""«Простими словами»: скільки пухляку лежить, скільки нападе, чи буде сонце, і що це означає.

Сніг рахує src/slope.py (окремо для верху/середини/низу, з морозом, осіданням, вітром і ратраком).
«Пухляк поруч» — незайманий сніг за 72 год після останньої відлиги чи дощу (поза ратраком);
«на трасі» — що нападало після нічного ратрака.
"""
from __future__ import annotations

from datetime import datetime, time, timedelta

from . import slope
from .scoring import Hourly
from .util import day_name, fmt_date, fmt_temp

H = timedelta(hours=1)


def model_range(per_model: dict[str, Hourly], a: datetime, b: datetime, sc: dict) -> tuple[float, float] | None:
    """Розкид моделей щодо нового снігу (см) на середині схилу за (a, b]."""
    vals = []
    for h in per_model.values():
        if not h.covers(a.date()) and not h.covers(b.date()):
            continue
        t = h.values("mid", "temperature_2m", a, b, include_start=False)
        if t and all(v is not None for v in t):
            v = slope.new_snow_cm(h, "mid", a, b, sc)
            if v is not None:
                vals.append(v)
    return (min(vals), max(vals)) if len(vals) >= 2 else None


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
    elif card.get("piste_cm", 0) >= 5 and p >= 5:
        parts.append(f"На трасі зранку свіжий шар ~{card['piste_text']} см — бери перші підйоми, до ~11:00 розкатають."
                     + (" І ще сонце — кайф." if s >= 4 else ""))
    elif p >= 15:
        parts.append("Багато пухляку поруч із трасами!" + (" Але сіро — бери лінзу для поганої видимості й тримайся ближче до лісу."
                                          if s < 1.5 else " І ще сонце — кайф."))
    elif p >= 5:
        parts.append("Траси вкатані, пухляк — поруч із трасами й на узліссі." + (" Сонця не чекай." if s < 1 else ""))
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


def _cm(x: float | None) -> str:
    return "?" if x is None else cm_text(x)


def build(cons: Hourly, per_model: dict[str, Hourly], days: list[dict], now: datetime, cfg: dict,
          official: dict | None) -> dict:
    sk = cfg["ski_hours"]
    sc = slope.params(cfg)
    ski_len = sk["end"] - sk["start"]
    nowh = now.replace(minute=0, second=0, microsecond=0, tzinfo=None)
    sims = slope.simulate_all(cons, cfg)
    elevs = cfg.get("elevations", {})
    mid = sims.get("mid")
    cards = []
    titles = ["Сьогодні", "Завтра", "Післязавтра"]
    for k, d in enumerate(days[:3]):
        dd = datetime.fromisoformat(d["date"])
        d0 = datetime.combine(dd.date(), time(0))
        s0, s1 = d0 + timedelta(hours=sk["start"]), d0 + timedelta(hours=sk["end"])
        closed = k == 0 and nowh >= s1
        if k == 0:
            at = nowh
            powder_label = "Пухляку поруч з трасою зараз"
            windows = [("ще сьогодні", nowh, d0 + 24 * H)]
            if nowh < s0:
                slope_hint = "Зараз. На трасі — що нападало після ратрака; з 9:00 його розкатують, до ~11:00."
            elif nowh.hour < sc["first_tracks_until"]:
                slope_hint = "Зараз. Свіже на трасі вже розкатують — поспіши, до ~11:00."
            else:
                slope_hint = "Зараз. Свіже на трасі вже розкатане лижниками; пухляк — поруч із трасою."
        else:
            at = s0
            powder_label = "Пухляку поруч з трасою зранку"
            windows = [("за ніч (до 9:00)", max(nowh, s0 - 17 * H), s0), ("вдень", s0, s1)]
            slope_hint = ("О 9:00. Ратрак вкатує трасу ввечері (~22:00): на трасі — лише те, що нападало після "
                          "нього, і до ~11:00 його розкатають. «Поруч» — незайманий сніг біля трас і на узліссі.")
        st = mid.at(at) if mid else None
        off_cm = st.off_cm if st and st.known else None
        piste_cm = st.piste_cm if st and st.known else None
        note = []
        if st and st.spoiled_at:
            note.append(f"після відлиги/дощу ({day_name(st.spoiled_at.date(), True)} "
                        f"{st.spoiled_at:%H}:00) — під ним наст")
        elif off_cm is not None:
            note.append("нападало за останні дні, вже трохи осів; відлиги не було")
        if st and st.blown_frac >= sc["blown_note_frac"]:
            note.append("вітер здуває з відкритих місць — шукай у лісі й за перегинами")
        new = []
        for label, a, b in windows:
            cm = slope.new_snow_cm(cons, "mid", a, b, sc) or 0.0
            rng = model_range(per_model, a, b, sc)
            new.append({"when": label, "cm": cm_text(cm),
                        "range": f"{rng[0]:.0f}–{rng[1]:.0f}" if rng and rng[1] - rng[0] >= 2 else None})
        prof = [{**r, "piste": cm_text(r["piste_cm"]), "off": cm_text(r["off_cm"])}
                for r in slope.profile(sims, at, cfg, elevs)]
        for r in prof:
            r.pop("spoiled_at", None)
        card = {
            "title": titles[k], "date": d["date"], "day": f"{day_name(dd.date())} {fmt_date(dd.date())}",
            "closed": closed, "powder_label": powder_label, "powder_cm": round(off_cm or 0),
            "powder_text": _cm(off_cm), "powder_note": "; ".join(note),
            "piste_cm": round(piste_cm or 0), "piste_text": _cm(piste_cm),
            "slope": prof, "slope_hint": slope_hint,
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
        d0 = datetime.combine(dd.date(), time(0))
        st = mid.at(d0 + timedelta(hours=sk["start"])) if mid else None
        known = bool(st and st.known)
        sun = sun_words(d["metrics"], ski_len)
        week.append({"date": d["date"], "day": f"{day_name(dd.date(), True)} {fmt_date(dd.date())}",
                     "powder": _cm(st.off_cm if known else None),
                     "piste": _cm(st.piste_cm if known else None),
                     "new": _cm(slope.new_snow_cm(cons, "mid", d0, d0 + 24 * H, sc)),
                     "sun_icon": sun[0], "sun": sun[1].split(",")[0].split(" (")[0],
                     "temp": f"{fmt_temp(d['metrics'].get('tmin_mid'))}…{fmt_temp(d['metrics'].get('tmax_mid'))}",
                     "label": d["label"], "label_key": d["label_key"], "bluebird": d.get("bluebird"),
                     "past": d.get("past_ski", False)})

    # головний рядок у шапці: сьогодні, а ввечері — вже завтра
    main = next((c for c in cards if not c["closed"]), cards[0] if cards else None)
    headline, headline_sub = "", ""
    if main:
        sun_t = main["sun"][1].split(",")[0].split(" (")[0].lower()
        when = " зранку" if main["title"] != "Сьогодні" else ""
        headline = (f"{main['title']}{when}: {main['powder_text']} см пухляку · {sun_t} · "
                    f"{main['temp'].split(',')[0].lower()}")
        if main["slope"]:
            headline_sub = ("🎿 На трасі свіжого (після ратрака): "
                            + " · ".join(f"{r['name'].lower()} {r['piste']}" for r in main["slope"]) + " см")
    off = official or {}
    return {
        "cards": cards, "week": week, "headline": headline, "headline_sub": headline_sub,
        "snow_depth_cm": off.get("snow_depth_cm"), "snow_depth_issued": off.get("snow_depth_issued"),
        "official_cached": bool(off.get("from_cache")), "events": off.get("events", []),
        "official_url": off.get("source"),
    }
