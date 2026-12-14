"""Збирає консенсус моделей, рахує метрики та оцінки по днях і готує все для сайту/алертів."""
from __future__ import annotations

import logging
from datetime import date, datetime, time, timedelta

from . import plain, scoring, slope
from .fetch import HOURLY_VARS
from .scoring import ELEVS, Hourly
from .util import (circular_mean, clamp, day_name, fmt_date, fmt_day, fmt_temp, mean, percentile, r1, vsum,
                   weather_info, wind_dir)

log = logging.getLogger("dragobrat.analyze")


# ─────────────────────── Консенсус ───────────────────────

def _mode(vals: list) -> float | None:
    v = [int(x) for x in vals if x is not None]
    if not v:
        return None
    return float(max(set(v), key=lambda c: (v.count(c), c)))


def _fill_freezing_level(data: dict, n: int, cfg: dict) -> bool:
    """Якщо моделі не дають нульову ізотерму — оцінюємо з T на верху (вертикальний градієнт).
    Повертає True, якщо довелося оцінювати хоча б частину годин."""
    top_m = cfg["elevations"]["top"]
    lapse = cfg["thresholds"]["thaw"]["lapse_rate_c_per_km"]
    t_top = data.get("top", {}).get("temperature_2m") or [None] * n
    estimated = False
    for e in ELEVS:
        if e not in data:
            continue
        fl = data[e].get("freezing_level_height") or [None] * n
        out = []
        for i in range(n):
            if fl[i] is not None:
                out.append(fl[i])
            elif t_top[i] is not None:
                out.append(max(0.0, top_m + t_top[i] * 1000.0 / lapse))
                estimated = True
            else:
                out.append(None)
        data[e]["freezing_level_height"] = out
    return estimated


SNOW_CM_PER_MM = 0.7  # Open-Meteo: 7 см снігу ≈ 10 мм води


def _add_liquid(models: dict) -> None:
    """Рідкі опади = precipitation − сніг у водному еквіваленті (≥ rain).
    Змінна rain в Open-Meteo не містить конвективних злив (showers), а precipitation — містить."""
    for data in models.values():
        for vars_ in data.values():
            pr, sn, rn = vars_.get("precipitation"), vars_.get("snowfall"), vars_.get("rain")
            if pr is None:
                continue
            out = []
            for i, p in enumerate(pr):
                if p is None:
                    out.append(None)
                    continue
                s = (sn[i] if sn and sn[i] is not None else 0.0) / SNOW_CM_PER_MM
                liq = max(0.0, p - s, (rn[i] if rn and rn[i] is not None else 0.0))
                out.append(round(liq, 2) if liq >= 0.05 else 0.0)
            vars_["liquid"] = out


def build_hourly(raw: dict, cfg: dict) -> tuple[Hourly, dict[str, Hourly], bool]:
    times = raw["times"]
    n = len(times)
    models = raw["models"]
    _add_liquid(models)
    cons: dict[str, dict[str, list]] = {}
    for e in ELEVS:
        cons[e] = {}
        for var in HOURLY_VARS + ["liquid"]:
            series = [models[m][e][var] for m in models if e in models[m] and var in models[m][e]]
            if not series:
                continue
            col = []
            for i in range(n):
                vals = [s[i] for s in series if i < len(s)]
                if var == "wind_direction_10m":
                    col.append(circular_mean(vals))
                elif var == "weather_code":
                    col.append(_mode(vals))
                else:
                    col.append(mean(vals))
            cons[e][var] = col
    fl_est = _fill_freezing_level(cons, n, cfg)
    per_model = {}
    for m, data in models.items():
        d = {e: dict(v) for e, v in data.items()}
        _fill_freezing_level(d, n, cfg)
        per_model[m] = Hourly(times, d)
        slope.add_snow_cm(per_model[m], cfg)
    ch = Hourly(times, cons)
    slope.add_snow_cm(ch, cfg)   # «справжні» см з урахуванням морозу на кожній висоті
    return ch, per_model, fl_est


# ─────────────────────── Ансамбль ───────────────────────

def _scale_ensemble_snow(st: dict, cons: Hourly, day: date, cfg: dict) -> None:
    """Ансамбль дає snowfall у «модельних» см (вода × 0.7). Переводимо в наші см тим самим
    коефіцієнтом, що й консенсус цього дня (а без снігу в консенсусі — за пухкістю при T дня)."""
    if cons.snow_var() != "snow_cm":
        return
    sk = cfg["ski_hours"]
    s0 = datetime.combine(day, time(sk["start"]))
    a, b = s0 - timedelta(hours=24), datetime.combine(day, time(sk["end"]))
    ours, om = cons.acc("mid", "snow_cm", a, b), cons.acc("mid", "snowfall", a, b)
    if ours is not None and om is not None and om >= 0.3:
        k = ours / om
    else:
        t = mean(cons.values("mid", "temperature_2m", a, b))
        k = slope.slr(t, None, cfg["slope"]) / 7.0 if t is not None else 1.0
    # ансамбль і консенсус можуть по-різному ділити опади на сніг/дощ — тримаємо k у фізичних межах пухкості
    curve = [v for _, v in cfg["slope"]["slr_curve"]]
    k = clamp(k, min(curve) / 7.0, max(curve) / 7.0)
    for p in (10, 50, 90):
        if st.get(f"snow_p{p}") is not None:
            st[f"snow_p{p}"] = r1(st[f"snow_p{p}"] * k)


def ensemble_day_stats(ens: dict | None, day: date, cfg: dict) -> dict | None:
    if not ens:
        return None
    times = [datetime.fromisoformat(t) for t in ens["times"]]
    sk = cfg["ski_hours"]
    d0 = datetime.combine(day, time(0))
    s0, s1 = d0 + timedelta(hours=sk["start"]), d0 + timedelta(hours=sk["end"])
    fresh_idx = [i for i, t in enumerate(times) if s0 - timedelta(hours=24) < t <= s1]
    ski_idx = [i for i, t in enumerate(times) if s0 <= t <= s1]
    if not ski_idx:
        return None
    snows, clouds = [], []
    for model, vars_ in ens["elevations"].get("mid", {}).items():
        for member in vars_.get("snowfall", []):
            vals = [member[i] for i in fresh_idx]
            if sum(v is not None for v in vals) >= len(vals) * 0.8:  # член має покривати вікно
                snows.append(vsum(vals) or 0.0)
        for member in vars_.get("cloud_cover", []):
            c = mean(member[i] for i in ski_idx)
            if c is not None:
                clouds.append(c)
    if not snows and not clouds:
        return None
    out = {"members": max(len(snows), len(clouds))}
    for name, arr in (("snow", snows), ("cloud", clouds)):
        for p in (10, 50, 90):
            out[f"{name}_p{p}"] = r1(percentile(arr, p))
    return out


# ─────────────────────── Тексти ───────────────────────

def sky_word(cloud: float | None) -> str:
    if cloud is None:
        return "небо невідоме"
    if cloud < 25:
        return "ясно"
    if cloud < 50:
        return "мінлива хмарність"
    if cloud < 80:
        return "хмарно з проясненнями"
    return "хмарно"


def temp_phrase(m: dict) -> str:
    tmax, tmin = m.get("tmax_mid"), m.get("tmin_mid")
    if tmax is None:
        return ""
    if tmax <= -2:
        return f"мороз {fmt_temp(tmin)}…{fmt_temp(tmax)}"
    if tmax <= 1:
        return f"біля нуля ({fmt_temp(tmin)}…{fmt_temp(tmax)})"
    return f"тепло, до {fmt_temp(tmax)}"


def day_summary(d: dict) -> str:
    m = d["metrics"]
    parts = []
    fresh = m.get("fresh_cm") or 0
    if fresh >= 1:
        parts.append(f"нового снігу за добу ~{fresh:.0f} см")
    parts.append(sky_word(m.get("cloud_pct")))
    tp = temp_phrase(m)
    if tp:
        parts.append(tp)
    g = m.get("gust_max_kmh")
    if g is not None and g > 40:
        parts.append(f"пориви до {g:.0f} км/год")
    return ", ".join(parts)


def verdict(days: list[dict]) -> dict:
    scored = [d for d in days if d.get("overall") is not None and not d.get("past_ski")]
    if not scored:
        return {"text": "Немає даних для оцінки днів.", "best_date": None}
    best = max(scored, key=lambda d: (d["overall"], -d["index"]))
    dd = date.fromisoformat(best["date"])
    head = f"{day_name(dd)} {fmt_date(dd)}"
    summ = day_summary(best)
    if best["bluebird"]:
        text = f"💎 Їхати! Найкращий день — {head}: BLUEBIRD після снігопаду, {summ}."
    elif best["label_key"] == "bad":
        text = f"Катання найближчі дні так собі. Найменш погано — {head}: {summ}."
    else:
        text = f"Найкращий день — {head}: {summ}."
    return {"text": text, "best_date": best["date"], "best_label": best["label"],
            "best_overall": best["overall"], "confidence": best["confidence"]["text"]}


# ─────────────────────── Головна функція ───────────────────────

def _daily_astro(raw: dict) -> dict[str, dict]:
    daily = raw.get("daily") or {}
    out: dict[str, dict] = {}
    for i, d in enumerate(daily.get("time", [])):
        rec = {}
        for m, vars_ in daily.get("models", {}).items():
            for k in ("sunrise", "sunset"):
                if k not in rec and vars_.get(k) and i < len(vars_[k]) and vars_[k][i]:
                    rec[k] = vars_[k][i][11:16]
        out[d] = rec
    return out


def _metrics_for_charts(m: dict | None) -> dict:
    keys = ("fresh_cm", "snow_day_cm", "cloud_pct", "cloud_low_pct", "sun_h", "tmin_mid", "tmax_mid",
            "rain_day_mm", "gust_max_kmh")
    return {k: r1(m.get(k)) if m else None for k in keys}


def _round_metrics(m: dict) -> dict:
    out = {}
    for k, v in m.items():
        out[k] = round(v, 1) if isinstance(v, float) else v
    return out


def analyze(raw: dict, ens: dict | None, cfg: dict, now: datetime, official: dict | None = None) -> dict:
    cons, per_model, fl_est = build_hourly(raw, cfg)
    model_names = cfg["forecast"]["models"]
    today = now.date()
    n_days = int(cfg["forecast"].get("days", 10))
    astro = _daily_astro(raw)

    days = []
    for i in range(n_days):
        d = today + timedelta(days=i)
        m = scoring.day_metrics(cons, d, cfg)
        if m is None:
            log.warning("Немає даних на %s — день пропущено", d)
            continue
        sc = scoring.score_day(m, cfg)
        pm = {}
        for name, h in per_model.items():
            if not h.covers_fully(d, cfg):   # модель обривається посеред дня — не порівнюємо
                continue
            mm = scoring.day_metrics(h, d, cfg)
            if mm:
                s = scoring.score_day(mm, cfg)
                pm[name] = {"fresh_cm": r1(mm["fresh_cm"]), "cloud_pct": r1(mm["cloud_pct"]),
                            "tmean_mid": r1(mm["tmean_mid"]), "gust_max_kmh": r1(mm["gust_max_kmh"]),
                            "overall": s["overall"], "label": s["label"], "label_key": s["label_key"]}
        ens_stats = ensemble_day_stats(ens, d, cfg)
        if ens_stats and m:
            _scale_ensemble_snow(ens_stats, cons, d, cfg)
        conf = scoring.confidence(i, pm, ens_stats, cfg)
        code_icon, code_text = weather_info(m.get("weather_code"))
        days.append({
            "date": d.isoformat(), "index": i, "weekday": day_name(d), "title": fmt_day(d),
            # сьогодні після закриття схилів — не радимо цей день
            "past_ski": i == 0 and now.hour >= cfg["ski_hours"]["end"],
            "metrics": _round_metrics(m), **sc,
            "per_model": pm, "ensemble": ens_stats, "confidence": conf,
            "icon": code_icon, "sky": code_text,
            "sunrise": astro.get(d.isoformat(), {}).get("sunrise"),
            "sunset": astro.get(d.isoformat(), {}).get("sunset"),
            "wind_dir": wind_dir(m.get("wind_dir")),
        })
    for d in days:
        d["summary"] = day_summary(d)

    # Що було останні дні
    past = []
    past_days = int(cfg["forecast"].get("past_days", 3))
    for k in range(past_days, 0, -1):
        d = today - timedelta(days=k)
        m = scoring.day_metrics(cons, d, cfg)
        if not m:
            continue
        past.append({"date": d.isoformat(), "title": fmt_day(d),
                     "snow_cm": r1(m["snow_day_cm"]), "rain_mm": r1(m["rain_day_mm"]),
                     "tmin_mid": r1(m["tmin_mid"]), "tmax_mid": r1(m["tmax_mid"]),
                     "tmax_top": r1(m["tmax_top"]), "thaw": m["thaw"]})

    return {
        "generated_at": now.isoformat(timespec="minutes"),
        "stale": False,
        "location": cfg["location"],
        "elevations": cfg["elevations"],
        "ski_hours": cfg["ski_hours"],
        "models": {m: model_names.get(m, m) for m in raw["models"]},
        "failed_models": {model_names.get(m, m): r for m, r in (raw.get("failed_models") or {}).items()},
        "ensemble_models": _ens_labels(ens, cfg),
        "freezing_level_estimated": fl_est,
        "verdict": verdict(days),
        "days": days,
        "past": past,
        "past_summary": past_summary(past, cons, today, cfg),
        "plain": plain.build(cons, per_model, days, now, cfg, official) if days else None,
        "official": official,
        "hourly72": hourly_table(cons, now),
        "charts": chart_data(cons, per_model, raw, cfg, today, past_days, n_days),
    }


def _ens_labels(ens: dict | None, cfg: dict) -> list[str]:
    if not ens:
        return []
    names = cfg["forecast"].get("ensemble_models") or {}
    out = []
    for suffix, v in ens["elevations"].get("mid", {}).items():
        label = names.get(suffix) or next((lbl for k, lbl in names.items() if suffix.startswith(k)), suffix)
        out.append(f"{label} ({len(v.get('snowfall', []))})")
    return out


def past_summary(past: list[dict], cons: Hourly, today: date, cfg: dict) -> list[str]:
    if not past:
        return ["Немає даних про минулі дні."]
    lines = []
    snow = sum(p["snow_cm"] or 0 for p in past)
    rain = sum(p["rain_mm"] or 0 for p in past)
    lines.append(f"❄️ Сніг за {len(past)} дні: ~{snow:.0f} см" if snow >= 1 else f"❄️ Снігу за {len(past)} дні майже не було")
    thaws = [p for p in past if p["thaw"]]
    if thaws:
        warm = max(thaws, key=lambda p: p["tmax_top"] or -99)
        lines.append(f"💧 Відлига: {', '.join(p['title'] for p in thaws)} (до {fmt_temp(warm['tmax_top'])} на верху) — можливий наст")
    else:
        lines.append("🥶 Відлиги не було — сніг не підтавав")
    if rain >= 0.5:
        lines.append(f"🌧 Дощ: ~{rain:.1f} мм — на схилах може бути лід")
    sd = [v for v in cons.values("mid", "snow_depth", datetime.combine(today, time(0)), datetime.combine(today, time(12))) if v is not None]
    if sd:
        lines.append(f"📏 Сніговий покрив (модельна оцінка): ~{sd[-1] * 100:.0f} см на 1500 м")
    return lines


def hourly_table(cons: Hourly, now: datetime) -> list[dict]:
    start = now.replace(minute=0, second=0, microsecond=0)
    rows = []
    for i, t in enumerate(cons.times):
        if t < start:
            continue
        if len(rows) >= 72:
            break
        g = lambda e, v: cons.series(e, v)[i]  # noqa: E731
        icon, text = weather_info(g("mid", "weather_code"))
        rows.append({
            "t": t.isoformat(timespec="minutes"), "day": fmt_day(t.date()), "hour": f"{t.hour:02d}",
            "icon": icon, "sky": text,
            "t_mid": r1(g("mid", "temperature_2m")), "t_top": r1(g("top", "temperature_2m")),
            "feel_top": r1(g("top", "apparent_temperature")),
            "snow": r1(g("mid", cons.snow_var())), "rain": r1(g("mid", cons.rain_var())),
            "cloud": r1(g("mid", "cloud_cover")), "cloud_low": r1(g("mid", "cloud_cover_low")),
            "wind": r1(g("top", "wind_speed_10m")), "gust": r1(g("top", "wind_gusts_10m")),
            "dir": wind_dir(g("top", "wind_direction_10m")),
            "vis": None if g("mid", "visibility") is None else round(g("mid", "visibility") / 1000, 1),
            "fl": None if g("mid", "freezing_level_height") is None else round(g("mid", "freezing_level_height")),
            "hum": r1(g("mid", "relative_humidity_2m")),
        })
    return rows


def _max_series(series: list[list], n: int) -> list:
    out = []
    for i in range(n):
        vals = [s[i] for s in series if i < len(s) and s[i] is not None]
        out.append(max(vals) if vals else None)
    return out


def chart_data(cons: Hourly, per_model: dict[str, Hourly], raw: dict, cfg: dict,
               today: date, past_days: int, n_days: int) -> dict:
    names = cfg["forecast"]["models"]
    r = lambda s: [r1(v) for v in s]  # noqa: E731
    hourly = {
        "t": [t.isoformat(timespec="minutes") for t in cons.times],
        "t_low": r(cons.series("low", "temperature_2m")),
        "t_mid": r(cons.series("mid", "temperature_2m")),
        "t_top": r(cons.series("top", "temperature_2m")),
        "fl": [None if v is None else round(v) for v in cons.series("mid", "freezing_level_height")],
        "gust": r(cons.series("top", "wind_gusts_10m")),
        # Open-Meteo перераховує під висоту лише температуру, тож вітер на 1500 і 1700 м однаковий;
        # корисніше показати найгіршу модель.
        "gust_max_model": r(_max_series([h.series("top", "wind_gusts_10m") for h in per_model.values()
                                         if h.has("top", "wind_gusts_10m")], len(cons.times))),
        "cloud": r(cons.series("mid", "cloud_cover")),
        "cloud_low": r(cons.series("mid", "cloud_cover_low")),
        # для анімованої сцени на сайті: снігопад, вітер і його напрямок
        "snow": r(cons.series("mid", cons.snow_var())),
        "wind": r(cons.series("top", "wind_speed_10m")),
        "wdir": [None if v is None else round(v) for v in cons.series("top", "wind_direction_10m")],
        "snow_depth": {names.get(m, m): [None if v is None else round(v * 100) for v in h.series("mid", "snow_depth")]
                       for m, h in per_model.items() if h.has("mid", "snow_depth")},
    }
    dates = [today + timedelta(days=k) for k in range(-past_days, n_days)]
    daily = {"dates": [d.isoformat() for d in dates], "labels": [fmt_day(d) for d in dates],
             "today_index": past_days, "snow_by_model": {}, "sun_h": [], "cloud": []}
    for m, h in per_model.items():
        vals = []
        for d in dates:
            d0 = datetime.combine(d, time(0))
            day_vals = h.values("mid", h.snow_var(), d0, d0 + timedelta(hours=24), include_start=False)
            full = len(day_vals) == 24 and all(v is not None for v in day_vals)
            vals.append(r1(sum(day_vals)) if full else None)   # неповний день — не малюємо
        daily["snow_by_model"][names.get(m, m)] = vals
    for d in dates:
        mm = _metrics_for_charts(scoring.day_metrics(cons, d, cfg))
        daily["sun_h"].append(mm["sun_h"])
        daily["cloud"].append(mm["cloud_pct"])
    return {"hourly": hourly, "daily": daily}
