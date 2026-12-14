"""Оцінки дня для катання: ПУХЛЯК, СОНЦЕ, БЕЗПЕКА, ЗАГАЛЬНА + прапорці, лавинний
індикатор і впевненість прогнозу.

Конвенції Open-Meteo: значення сум (сніг, дощ, сонце) у момент T — це сума за
попередню годину, тому вікна сум беремо як (start, end]. Миттєві величини
(температура, хмарність, вітер) — як [start, end].
"""
from __future__ import annotations

import bisect
from datetime import date, datetime, time, timedelta

from .util import circular_mean, clamp, mean, vmax, vmin, vsum

ELEVS = ("low", "mid", "top")
AVALANCHE_LEVELS = ["низький", "помірний", "значний", "високий"]
CONFIDENCE_LEVELS = ["низька", "середня", "висока"]
LABELS = {"top": "ТОП", "ok": "Норм", "meh": "Так собі", "bad": "Не їдь"}


class Hourly:
    """Погодинні ряди за висотами: data[elev][var] = [значення на кожну годину]."""

    def __init__(self, times, data: dict[str, dict[str, list]]):
        self.times = [t if isinstance(t, datetime) else datetime.fromisoformat(t) for t in times]
        self.data = data

    def has(self, elev: str, var: str) -> bool:
        vals = self.data.get(elev, {}).get(var)
        return bool(vals) and any(v is not None for v in vals)

    def series(self, elev: str, var: str) -> list:
        return self.data.get(elev, {}).get(var) or [None] * len(self.times)

    def _range(self, start: datetime, end: datetime, include_start: bool, include_end: bool):
        lo = (bisect.bisect_left if include_start else bisect.bisect_right)(self.times, start)
        hi = (bisect.bisect_right if include_end else bisect.bisect_left)(self.times, end)
        return range(lo, hi)

    def pairs(self, elev, var, start, end, include_start=True, include_end=True):
        s = self.series(elev, var)
        return [(self.times[i], s[i]) for i in self._range(start, end, include_start, include_end)]

    def values(self, elev, var, start, end, include_start=True, include_end=True) -> list:
        s = self.series(elev, var)
        return [s[i] for i in self._range(start, end, include_start, include_end)]

    def acc(self, elev, var, start, end) -> float | None:
        """Сума за (start, end]."""
        if not self.has(elev, var):
            return None
        return vsum(self.values(elev, var, start, end, include_start=False))

    def covers_fully(self, day: date, cfg: dict) -> bool:
        """Модель має всі години вікна свіжого снігу і лижного часу (не обривається посеред дня)."""
        sk = cfg["ski_hours"]
        d0 = datetime.combine(day, time(0))
        s0, s1 = d0 + timedelta(hours=sk["start"]), d0 + timedelta(hours=sk["end"])
        t = self.values("mid", "temperature_2m", s0 - timedelta(hours=24), s1, include_start=False)
        return bool(t) and all(v is not None for v in t) and len(t) == 24 + sk["end"] - sk["start"]

    def rain_var(self) -> str:
        """«liquid» (дощ + зливи, з precipitation) якщо є, інакше rain."""
        return "liquid" if self.has("mid", "liquid") else "rain"

    def snow_var(self) -> str:
        """«snow_cm» (наш розрахунок: сніг на кожній висоті, пухкість від морозу) якщо є, інакше snowfall
        з Open-Meteo (1 мм води = 0.7 см — для сухого снігу вдвічі менше реального)."""
        return "snow_cm" if self.has("mid", "snow_cm") else "snowfall"

    def covers(self, day: date) -> bool:
        d0 = datetime.combine(day, time(0))
        return self.has("mid", "temperature_2m") and any(
            v is not None for v in self.values("mid", "temperature_2m", d0, d0 + timedelta(hours=23)))


def interp_curve(x: float, curve: list) -> float:
    pts = sorted((float(a), float(b)) for a, b in curve)
    if x <= pts[0][0]:
        return pts[0][1]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return pts[-1][1]


def _mean_mid_top(h: Hourly, var: str, start, end) -> float | None:
    return mean([h.acc("mid", var, start, end), h.acc("top", var, start, end)])


def _mode_code(codes: list) -> int | None:
    vals = [int(c) for c in codes if c is not None]
    if not vals:
        return None
    counts: dict[int, int] = {}
    for c in vals:
        counts[c] = counts.get(c, 0) + 1
    return max(counts, key=lambda c: (counts[c], c))


# ─────────────────────────── Метрики дня ───────────────────────────

def day_metrics(h: Hourly, day: date, cfg: dict) -> dict | None:
    """Сирі метрики дня. None — якщо на цей день немає даних."""
    if not h.covers(day):
        return None
    th = cfg["thresholds"]
    sk = cfg["ski_hours"]
    d0 = datetime.combine(day, time(0))
    d_end = d0 + timedelta(hours=23)
    s0 = d0 + timedelta(hours=sk["start"])
    s1 = d0 + timedelta(hours=sk["end"])
    H = timedelta(hours=1)
    RAIN = h.rain_var()
    m: dict = {"date": day.isoformat(), "missing": []}

    # Сніг/дощ
    SNOW = h.snow_var()
    m["fresh_cm"] = _mean_mid_top(h, SNOW, s0 - 24 * H, s1)
    m["snow_36h_cm"] = _mean_mid_top(h, SNOW, s0 - 36 * H, s0)
    m["snow_48h_cm"] = _mean_mid_top(h, SNOW, s1 - 48 * H, s1)
    m["snow_day_cm"] = h.acc("mid", SNOW, d0, d0 + 24 * H)
    # для лавин — «модельні» см (водний еквівалент × 0.7): пороги звірені з ЦГМ саме в цій шкалі
    m["snow_48h_w_cm"] = _mean_mid_top(h, "snowfall", s1 - 48 * H, s1)
    m["rain_fresh_mm"] = h.acc("mid", RAIN, s0 - 24 * H, s1)
    m["rain_ski_mm"] = h.acc("mid", RAIN, s0, s1)
    m["rain_day_mm"] = h.acc("mid", RAIN, d0, d0 + 24 * H)
    m["precip_day_mm"] = h.acc("mid", "precipitation", d0, d0 + 24 * H)
    if m["fresh_cm"] is None:
        m["missing"].append("сніг")

    # Небо (лижний час)
    m["cloud_pct"] = mean(h.values("mid", "cloud_cover", s0, s1))
    m["cloud_low_pct"] = mean(h.values("mid", "cloud_cover_low", s0, s1))
    sun_s = h.acc("mid", "sunshine_duration", s0, s1)
    m["sun_h"] = None if sun_s is None else sun_s / 3600.0
    m["visibility_m"] = vmin(h.values("mid", "visibility", s0, s1)) if h.has("mid", "visibility") else None
    m["weather_code"] = _mode_code(h.values("mid", "weather_code", s0, s1))
    if m["cloud_pct"] is None:
        m["missing"].append("хмарність")

    # Вітер / холод (лижний час)
    m["gust_max_kmh"] = vmax(h.values("mid", "wind_gusts_10m", s0, s1) + h.values("top", "wind_gusts_10m", s0, s1))
    m["wind_max_kmh"] = vmax(h.values("mid", "wind_speed_10m", s0, s1) + h.values("top", "wind_speed_10m", s0, s1))
    m["wind_dir"] = circular_mean(h.values("top", "wind_direction_10m", s0, s1))
    m["apparent_min_c"] = vmin(h.values("top", "apparent_temperature", s0, s1))
    if m["gust_max_kmh"] is None:
        m["missing"].append("пориви")

    # Температури на трьох висотах (весь день)
    for e in ELEVS:
        vals = h.values(e, "temperature_2m", d0, d_end)
        m[f"tmin_{e}"] = vmin(vals)
        m[f"tmax_{e}"] = vmax(vals)
    m["tmean_mid"] = mean(h.values("mid", "temperature_2m", d0, d_end))
    m["fl_max_m"] = vmax(h.values("mid", "freezing_level_height", d0, d_end))
    # Нульова ізотерма лише в години без інверсії (на верху не надто холодно)
    fl_req = th["thaw"].get("fl_requires_top_temp_c", -1.0)
    fl_pairs = h.pairs("mid", "freezing_level_height", d0, d_end)
    t_top = dict(h.pairs("top", "temperature_2m", d0, d_end))
    m["fl_max_eff_m"] = vmax(v for t, v in fl_pairs if t_top.get(t) is not None and t_top[t] >= fl_req)
    sd = h.values("mid", "snow_depth", s0, s1)
    m["snow_depth_cm"] = None if vmax(sd) is None else round(vmax(sd) * 100)

    # Мокрий сніг: година снігопаду при T(середина) > порога
    pw = th["powder"]
    snow_p = dict(h.pairs("mid", SNOW, s0 - 24 * H, s1, include_start=False))
    temp_p = dict(h.pairs("mid", "temperature_2m", s0 - 24 * H, s1, include_start=False))
    m["wet_snow"] = any(
        (sv or 0) >= pw["wet_snow_min_cm_h"] and temp_p.get(t) is not None and temp_p[t] > pw["wet_snow_temp_c"]
        for t, sv in snow_p.items())

    # НАСТ/ЛІД: за 72 год до ранку — підтавання або дощ, а потім мороз
    cr = th["crust"]
    lb0 = s0 - timedelta(hours=cr["lookback_h"])
    thaw_t = [t for t, v in h.pairs("mid", "temperature_2m", lb0, s0) if v is not None and v > cr["thaw_temp_c"]]
    thaw_t += [t for t, v in h.pairs("mid", RAIN, lb0, s0, include_start=False) if v is not None and v >= cr["rain_mm_h"]]
    m["crust"] = False
    if thaw_t:
        last = max(thaw_t)
        after = [v for t, v in h.pairs("mid", "temperature_2m", last, s1) if t > last and v is not None]
        m["crust"] = any(v <= cr["frost_temp_c"] for v in after)
    m["thaw_72h"] = bool(thaw_t)

    # ВІДЛИГА
    tw = th["thaw"]
    top_m = cfg["elevations"]["top"]
    m["thaw"] = bool((m["tmax_top"] is not None and m["tmax_top"] > tw["top_tmax_c"])
                     or (m["fl_max_eff_m"] is not None and m["fl_max_eff_m"] > top_m))

    # Дані для лавинного індикатора
    av = th["avalanche"]
    w0 = s1 - 48 * H
    m["gust_48h_max_kmh"] = vmax(h.values("top", "wind_gusts_10m", w0, s1))
    t_recent = vmax(h.values("mid", "temperature_2m", s1 - 24 * H, s1))
    t_low = vmin(h.values("mid", "temperature_2m", w0, s1))
    m["warming_c"] = None if t_recent is None or t_low is None else t_recent - t_low
    m["warming_to_c"] = t_recent
    m["rain_48h_mm"] = h.acc("mid", RAIN, w0, s1)
    m["avalanche"] = avalanche_level(m, av)
    return m


def avalanche_level(m: dict, av: dict) -> dict:
    s48_real = m.get("snow_48h_cm") or 0.0
    s48 = m.get("snow_48h_w_cm")
    s48 = s48_real if s48 is None else s48
    level, reasons = 0, []
    if s48 >= av["high_snow_48h_cm"]:
        level = 3
    elif s48 >= av["considerable_snow_48h_cm"]:
        level = 2
    elif s48 >= av["moderate_snow_48h_cm"]:
        level = 1
    if s48 >= av["moderate_snow_48h_cm"]:
        reasons.append(f"{s48_real:.0f} см снігу за 48 год (≈{s48 / 0.7:.0f} мм води)")
    if s48 >= av["min_fresh_for_bumps_cm"]:
        g = m.get("gust_48h_max_kmh")
        if g is not None and g > av["wind_kmh"]:
            level += 1
            reasons.append(f"вітер до {g:.0f} км/год переносить сніг (вітрові дошки)")
        warm = m.get("warming_c")
        rain = m.get("rain_48h_mm") or 0.0
        wt = m.get("warming_to_c")
        warm_hit = (warm is not None and wt is not None
                    and warm >= av["warming_delta_c"] and wt > av.get("warming_to_c", -1))
        if warm_hit or rain >= av["rain_mm"]:
            level += 1
            reasons.append("дощ на свіжий сніг" if rain >= av["rain_mm"] else f"різке потепління на {warm:.0f}°")
    level = min(level, 3)
    if not reasons:
        reasons.append("суттєвих снігопадів і вітру немає")
    return {"level": level, "name": AVALANCHE_LEVELS[level], "reasons": reasons}


# ─────────────────────────── Оцінки ───────────────────────────

def powder_score(m: dict, th: dict) -> tuple[float, list[str]]:
    pw, cr = th["powder"], th["crust"]
    fresh = m.get("fresh_cm") or 0.0
    score = interp_curve(fresh, pw["curve"])
    why = [f"свіжий сніг ~{fresh:.0f} см" if fresh >= 0.5 else "свіжого снігу немає"]
    if m.get("wet_snow") and fresh >= 0.5:
        score -= pw["wet_snow_penalty"]
        why.append("сніг мокрий (на середині > 0°)")
    if (m.get("rain_fresh_mm") or 0) >= pw["rain_mm"]:
        score -= pw["rain_penalty"]
        why.append(f"дощ {m['rain_fresh_mm']:.1f} мм")
    score = clamp(score)
    if m.get("crust") and fresh < cr["fresh_override_cm"]:
        if score > cr["powder_cap"]:
            score = cr["powder_cap"]
        why.append("НАСТ/ЛІД: підтавало, потім мороз")
    return round(score, 1), why


def sun_score(m: dict, th: dict, ski_len_h: float) -> tuple[float, list[str]]:
    st = th["sun"]
    cloud, low = m.get("cloud_pct"), m.get("cloud_low_pct")
    if cloud is None and low is None:
        return 5.0, ["немає даних про хмарність"]
    if cloud is None:
        cloud = low
    w = st["low_cloud_weight"] if low is not None else 0.0
    eff = (1 - w) * cloud + w * (low or 0.0)
    cloud_part = 10.0 * (1 - eff / 100.0)
    why = [f"хмарність {cloud:.0f}%" + (f" (низька {low:.0f}%)" if low is not None else "")]
    if m.get("sun_h") is not None:
        sun_part = 10.0 * min(1.0, m["sun_h"] / ski_len_h)
        score = 0.5 * cloud_part + 0.5 * sun_part
        why.append(f"сонця {m['sun_h']:.1f} год")
    else:
        score = cloud_part
    vis = m.get("visibility_m")
    if vis is not None:
        if vis < st["fog_visibility_m"]:
            score -= 3
            why.append(f"туман (видимість {vis:.0f} м)")
        elif vis < st["haze_visibility_m"]:
            score -= 1
            why.append(f"видимість {vis / 1000:.1f} км")
    return round(clamp(score), 1), why


def safety_score(m: dict, th: dict) -> tuple[float, list[str]]:
    wd, cd = th["wind"], th["cold"]
    why: list[str] = []
    cap = 10.0
    g = m.get("gust_max_kmh")
    if g is not None:
        if g > wd["gust_stop_kmh"]:
            cap = max(0.0, 2.0 * (1 - (g - wd["gust_stop_kmh"]) / (wd["gust_extreme_kmh"] - wd["gust_stop_kmh"])))
            why.append(f"пориви до {g:.0f} км/год — підйомники ймовірно стоять")
        elif g > wd["gust_warn_kmh"]:
            cap = 10.0 - 6.0 * (g - wd["gust_warn_kmh"]) / (wd["gust_stop_kmh"] - wd["gust_warn_kmh"])
            why.append(f"пориви до {g:.0f} км/год")
    pen = 0.0
    a = m.get("apparent_min_c")
    if a is not None:
        if a < cd["apparent_severe_c"]:
            pen += cd["severe_penalty"]
            why.append(f"відчувається як {a:.0f}° — ризик обмороження")
        elif a < cd["apparent_warn_c"]:
            pen += cd["warn_penalty"]
            why.append(f"відчувається як {a:.0f}°")
    if (m.get("rain_ski_mm") or 0) >= th["rain_ski_mm"]:
        pen += th["rain_ski_penalty"]
        why.append(f"дощ у лижний час ({m['rain_ski_mm']:.1f} мм)")
    av = m.get("avalanche") or {"level": 0, "name": AVALANCHE_LEVELS[0]}
    ap = th["avalanche_penalty"][av["level"]]
    if ap:
        pen += ap
        why.append(f"лавинний індикатор: {av['name']}")
    score = clamp(min(cap, 10.0 - pen))
    if not why:
        why.append("вітер слабкий, без небезпек")
    return round(score, 1), why


def label_for(overall: float, th: dict) -> tuple[str, str]:
    lb = th["labels"]
    if overall >= lb["top"]:
        return "top", LABELS["top"]
    if overall >= lb["ok"]:
        return "ok", LABELS["ok"]
    if overall >= lb["meh"]:
        return "meh", LABELS["meh"]
    return "bad", LABELS["bad"]


def is_bluebird(m: dict, th: dict) -> bool:
    bb = th["bluebird"]
    return bool(
        (m.get("snow_36h_cm") or 0) >= bb["snow_36h_cm"]
        and m.get("cloud_pct") is not None and m["cloud_pct"] < bb["cloud_max_pct"]
        and m.get("gust_max_kmh") is not None and m["gust_max_kmh"] < bb["gust_max_kmh"]
        and m.get("tmax_mid") is not None and m["tmax_mid"] <= bb["mid_tmax_c"]
    )


def score_day(m: dict, cfg: dict) -> dict:
    """Метрики → оцінки, мітка, прапорці."""
    th = cfg["thresholds"]
    ski_len = cfg["ski_hours"]["end"] - cfg["ski_hours"]["start"]
    p, p_why = powder_score(m, th)
    s, s_why = sun_score(m, th, ski_len)
    b, b_why = safety_score(m, th)
    w = th["weights"]
    overall = w["powder"] * p + w["sun"] * s + w["safety"] * b
    if b < th["safety_cap"]["below"]:
        overall = min(overall, th["safety_cap"]["max_overall"])
    overall = round(overall, 1)
    key, label = label_for(overall, th)
    flags = []
    bb = is_bluebird(m, th)
    if bb:
        flags.append({"code": "bluebird", "text": "BLUEBIRD ПІСЛЯ СНІГОПАДУ", "icon": "💎"})
    if m.get("crust"):
        flags.append({"code": "crust", "text": "НАСТ/ЛІД", "icon": "🧊"})
    if m.get("thaw"):
        flags.append({"code": "thaw", "text": "ВІДЛИГА", "icon": "💧"})
    g = m.get("gust_max_kmh")
    if g is not None and g > th["wind"]["gust_warn_kmh"]:
        stop = g > th["wind"]["gust_stop_kmh"]
        flags.append({"code": "wind_stop" if stop else "wind",
                      "text": "ВІТЕР: підйомники можуть стояти" if stop else "ВІТЕР", "icon": "💨"})
    if m["avalanche"]["level"] >= 2:
        flags.append({"code": "avalanche", "text": f"ЛАВИНИ: {m['avalanche']['name']}", "icon": "⚠️"})
    return {
        "powder": p, "sun": s, "safety": b, "overall": overall,
        "label": label, "label_key": key, "bluebird": bb, "flags": flags,
        "why": {"powder": p_why, "sun": s_why, "safety": b_why},
    }


# ─────────────────────────── Впевненість ───────────────────────────

def _spread(vals) -> tuple[float, float, float] | None:
    v = [x for x in vals if x is not None]
    if len(v) < 2:
        return None
    return max(v) - min(v), min(v), max(v)


def confidence(day_index: int, model_metrics: dict[str, dict], ens: dict | None, cfg: dict,
               model_labels: dict[str, str] | None = None) -> dict:
    """day_index: 0 = сьогодні. model_metrics: метрики дня по кожній моделі.
    ens: {snow_p10, snow_p50, snow_p90, cloud_p10, cloud_p90} або None."""
    c = cfg["thresholds"]["confidence"]
    n = day_index + 1
    if n <= c["high_days"]:
        base, reasons = 3, [f"{n}-й день — близька дальність"]
    elif n <= c["medium_days"]:
        base, reasons = 2, [f"{n}-й день — середня дальність"]
    else:
        base, reasons = 1, [f"{n}-й день — далека дальність, прогноз ще зміниться"]
    pen = 0
    mm = {k: v for k, v in model_metrics.items() if v}
    if len(mm) < c["min_models"]:
        pen += 1
        reasons.append(f"доступно лише {len(mm)} модел{'ь' if len(mm) == 1 else 'і'}")
    sp = _spread(v.get("fresh_cm") for v in mm.values())
    if sp and sp[0] > c["snow_spread_cm"]:
        pen += 1
        reasons.append(f"моделі розходяться щодо снігу: {sp[1]:.0f}–{sp[2]:.0f} см")
    sp = _spread(v.get("cloud_pct") for v in mm.values())
    if sp and sp[0] > c["cloud_spread_pct"]:
        pen += 1
        reasons.append(f"моделі розходяться щодо хмарності: {sp[1]:.0f}–{sp[2]:.0f}%")
    sp = _spread(v.get("tmean_mid") for v in mm.values())
    if sp and sp[0] > c["temp_spread_c"]:
        pen += 1
        reasons.append(f"моделі розходяться щодо температури на {sp[0]:.0f}°")
    if ens:
        if ens.get("snow_p90") is not None and ens["snow_p90"] - ens["snow_p10"] > c["ens_snow_width_cm"]:
            pen += 1
            reasons.append(f"ансамбль: сніг від {ens['snow_p10']:.0f} до {ens['snow_p90']:.0f} см (P10–P90)")
        if ens.get("cloud_p90") is not None and ens["cloud_p90"] - ens["cloud_p10"] > c["ens_cloud_width_pct"]:
            pen += 1
            reasons.append(f"ансамбль: хмарність від {ens['cloud_p10']:.0f} до {ens['cloud_p90']:.0f}%")
    level = base - (1 if pen >= 1 else 0) - (1 if pen >= 3 else 0)
    level = max(1, level)
    if pen == 0:
        reasons.append("моделі й ансамбль узгоджені" if ens else "моделі узгоджені")
    return {"level": level, "text": CONFIDENCE_LEVELS[level - 1], "reasons": reasons, "penalties": pen}
