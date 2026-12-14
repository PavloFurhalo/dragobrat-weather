"""Скільки пухкого снігу на трасі зверху вниз (1700 → 1500 → 1300 м).

Чому не просто snowfall з Open-Meteo:
  * моделі дають ОДНАКОВИЙ snowfall для всіх висот (перераховують під висоту лише температуру),
    а сантиметри рахують як «1 мм води = 0.7 см» — для сухого морозного снігу це вдвічі менше
    реального;
  * тому сніг рахуємо самі, окремо для кожної висоти, з опадів (мм води), температури й вологості.

Модель (груба, але фізична), щогодини для кожної висоти:
  1. Сніг чи дощ — за температурою «мокрого термометра» (Tw): Tw ≤ tw_snow_c — сніг,
     Tw ≥ tw_rain_c — дощ, між ними — частка.
  2. Пухкість: 1 мм води дає SLR/10 см снігу; SLR залежить від морозу (крива slr_curve) і менша
     при сильному вітрі (кристали ламаються).
  3. Осідання: кожен шар щогодини стає тоншим на settle_curve(T) (у першу добу вдвічі швидше).
  4. Вітер: сухий свіжий сніг (до 48 год) здуває з відкритих місць; верх відкритий найбільше,
     низ — у лісі.
  5. Відлига (T > thaw_temp_c) чи дощ на цій висоті — пухляк «зіпсовано» (далі наст/важкий сніг).
  6. Траса: щоночі о groom_hour ратрак вкатує все, що нападало; на трасі зранку лежить лише те,
     що нападало після ратрака. Поза трасою (поруч, на узліссі) — усе, що нападало за 72 год.
Шари, старші за powder_max_age_h, вже злежались і пухляком не рахуються.
"""
from __future__ import annotations

import bisect
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .scoring import Hourly, interp_curve
from .util import clamp

ORDER = ("top", "mid", "low")
NAMES = {"top": "Верх", "mid": "Середина", "low": "Низ"}


def pressure_hpa(z_m: float) -> float:
    """Стандартний тиск на висоті z (м)."""
    return 1013.25 * (1 - 2.25577e-5 * z_m) ** 5.25588


def _es(t: float) -> float:
    return 6.112 * math.exp(17.67 * t / (t + 243.5))


def wet_bulb(t: float, rh: float | None, p_hpa: float = 1013.25) -> float:
    """Температура мокрого термометра, °C: психрометричне рівняння при тиску на цій висоті
    (формула Стулла біля нуля помиляється на 0.4–0.7°). Без вологості — повертає T
    (тоді сніг рахується обережніше, бо Tw ≤ T)."""
    if rh is None:
        return t
    e = clamp(rh, 1.0, 100.0) / 100 * _es(t)
    lo, hi = t - 40.0, t
    for _ in range(40):
        m = (lo + hi) / 2
        if _es(m) - 6.6e-4 * (1 + 0.00115 * m) * p_hpa * (t - m) > e:
            hi = m
        else:
            lo = m
    return (lo + hi) / 2


def params(cfg: dict) -> dict:
    """Налаштування моделі + висоти станцій (для тиску)."""
    return {**cfg["slope"], "_elev": cfg.get("elevations", {})}


def snow_fraction(t: float, rh: float | None, sc: dict, elev: str | None = None) -> float:
    z = (sc.get("_elev") or {}).get(elev)
    tw = min(wet_bulb(t, rh, pressure_hpa(z) if z else 1013.25), t)
    lo, hi = sc["tw_snow_c"], sc["tw_rain_c"]
    return clamp((hi - tw) / (hi - lo), 0.0, 1.0)


def slr(t: float, wind_kmh: float | None, sc: dict) -> float:
    """Скільки см снігу дає 1 см води (snow-to-liquid ratio)."""
    r = interp_curve(t, sc["slr_curve"])
    w = wind_kmh or 0.0
    if w > sc["slr_wind_from_kmh"]:
        r *= max(sc["slr_wind_min_factor"], 1 - (w - sc["slr_wind_from_kmh"]) / 100)
    return r


def new_snow_cm(h: Hourly, elev: str, a: datetime, b: datetime, sc: dict) -> float | None:
    """Скільки свіжого (неосілого) снігу нападе за (a, b] на висоті elev. None — нема даних."""
    out, seen = 0.0, False
    for i in h._range(a, b, include_start=False, include_end=True):
        x = _hour(h, elev, i, sc)
        if x is None:
            continue
        seen = True
        out += x["snow_cm"]
    return out if seen else None


def _hour(h: Hourly, elev: str, i: int, sc: dict) -> dict | None:
    t = h.series(elev, "temperature_2m")[i]
    if t is None:
        return None
    pr = h.series(elev, "precipitation")[i]
    sf = h.series(elev, "snowfall")[i]
    if pr is None and sf is None:
        return None
    # загальні опади, мм води (snowfall у Open-Meteo = вода × 0.7 см)
    water = max(pr or 0.0, (sf or 0.0) / 0.7)
    rh = h.series(elev, "relative_humidity_2m")[i]
    wind = h.series(elev, "wind_speed_10m")[i]
    frac = snow_fraction(t, rh, sc, elev) if water > 0 else 1.0
    snow_w = water * frac
    return {"t": t, "wind": wind, "water": water, "frac": frac, "rain_mm": water - snow_w,
            "snow_cm": snow_w * slr(t, wind, sc) / 10.0}


@dataclass
class State:
    """Стан пухляку на одній висоті в момент часу."""
    off_cm: float = 0.0          # поза трасою (незайманий пухкий сніг)
    piste_cm: float = 0.0        # на трасі (після останнього ратрака)
    spoiled_at: datetime | None = None   # остання відлига/дощ (за вікно пухляку)
    blown_frac: float = 0.0      # яку частку свіжого снігу за 24 год здуло
    wet: bool = False            # сніг важкий/мокрий (T > wet_temp_c за останні 12 год)
    known: bool = True


@dataclass
class _Layer:
    t: datetime
    cm: float
    groomed: bool = False


@dataclass
class Sim:
    times: list[datetime]
    states: list[State] = field(default_factory=list)

    def at(self, t: datetime) -> State | None:
        i = bisect.bisect_right(self.times, t) - 1
        if i < 0 or i >= len(self.states):
            return None
        return self.states[i]


def _age_weight(age: timedelta, full_h: float, gone_h: float) -> float:
    """Пухляк поступово «злежується»: до full_h — повністю, далі лінійно до 0 на gone_h."""
    h = age.total_seconds() / 3600
    if h <= full_h:
        return 1.0
    return max(0.0, 1 - (h - full_h) / (gone_h - full_h))


def simulate(h: Hourly, elev: str, cfg: dict) -> Sim:
    """Погодинна симуляція пухляку на висоті elev за весь ряд даних.
    Значення з міткою T — сума за годину (T−1, T], тож усе, що «відбулося» в годину T, уже сталося."""
    sc = params(cfg)
    exposure = sc["exposure"][elev]
    thaw_c = cfg["thresholds"]["crust"]["thaw_temp_c"]
    rain_spoil = cfg["thresholds"]["crust"]["rain_mm_h"]
    full_h, gone_h = sc["powder_max_age_h"], sc["powder_fade_h"]
    loose_age = timedelta(hours=sc["drift_max_age_h"])
    layers: list[_Layer] = []
    sim = Sim(h.times)
    spoiled_at: datetime | None = None
    dep24: list[tuple[datetime, float, float]] = []   # (час, нападало, здуло)
    warm_until: datetime | None = None
    warm_run = 0
    for i, now in enumerate(h.times):
        x = _hour(h, elev, i, sc)
        if x is None:
            sim.states.append(State(known=False, spoiled_at=spoiled_at))
            continue
        t, wind = x["t"], x["wind"] or 0.0
        snowing = x["water"] > 0 and x["frac"] >= 0.5
        # відлига: кілька годин поспіль тепліше порога, коли не сніжить (поки падає сніг — це не відлига);
        # дощ: переважно рідкі опади (а не мокрий сніг з домішкою дощу)
        warm_run = warm_run + 1 if (t > thaw_c and not snowing) else 0
        rain = x["rain_mm"] >= rain_spoil and x["frac"] < 0.5
        if warm_run >= sc["thaw_hours"] or rain:
            layers.clear()
            spoiled_at = now
        if t > sc["wet_temp_c"] or x["rain_mm"] > 0.05:
            warm_until = now + timedelta(hours=12)
        # осідання
        rate = interp_curve(t, sc["settle_curve"])
        for ly in layers:
            k = rate * (sc["settle_first_day_factor"] if now - ly.t < timedelta(hours=24) else 1.0)
            ly.cm *= (1 - k)
        # новий сніг за цю годину
        if x["snow_cm"] > 0 and not rain:
            layers.append(_Layer(now, x["snow_cm"]))
        # вітер зриває сухий пухкий сніг з поверхні: шар не більше drift_cm_h за годину, зверху вниз
        blown = 0.0
        if t < sc["drift_max_temp_c"] and wind > sc["drift_from_kmh"]:
            budget = exposure * min(sc["drift_max_cm_h"], sc["drift_cm_per_kmh"] * (wind - sc["drift_from_kmh"]))
            for ly in reversed(layers):
                if budget <= 0 or now - ly.t > loose_age:
                    break
                take = min(ly.cm, budget)
                ly.cm -= take
                budget -= take
                blown += take
        # ратрак (о groom_hour) вкатує все, що нападало до цього часу включно
        if now.hour == sc["groom_hour"]:
            for ly in layers:
                ly.groomed = True
        dep24.append((now, x["snow_cm"], blown))
        dep24 = [d for d in dep24 if now - d[0] < timedelta(hours=24)]
        layers = [ly for ly in layers if now - ly.t < timedelta(hours=gone_h) and ly.cm > 0.01]
        if spoiled_at and now - spoiled_at >= timedelta(hours=gone_h):
            spoiled_at = None
        fell = sum(d[1] for d in dep24)
        sim.states.append(State(
            off_cm=sum(ly.cm * _age_weight(now - ly.t, full_h, gone_h) for ly in layers),
            piste_cm=sum(ly.cm for ly in layers if not ly.groomed),
            spoiled_at=spoiled_at,
            blown_frac=min(1.0, sum(d[2] for d in dep24) / fell) if fell > 0.5 else 0.0,
            wet=bool(warm_until and now <= warm_until),
        ))
    return sim


def add_snow_cm(h: Hourly, cfg: dict) -> None:
    """Додати похідні змінні: snow_cm (свіжий, неосілий сніг за годину, см) і liquid (дощ, мм)."""
    sc = params(cfg)
    for e in list(h.data):
        if not h.has(e, "temperature_2m"):
            continue
        snow, liq = [], []
        for i in range(len(h.times)):
            x = _hour(h, e, i, sc)
            snow.append(None if x is None else round(x["snow_cm"], 3))
            liq.append(None if x is None else round(x["rain_mm"], 3))
        h.data[e]["snow_cm"] = snow
        # рідкі опади з того самого поділу сніг/дощ — щоб одна й та сама година не була і снігом, і дощем
        h.data[e]["liquid"] = liq


def simulate_all(h: Hourly, cfg: dict) -> dict[str, Sim]:
    return {e: simulate(h, e, cfg) for e in ORDER if h.has(e, "temperature_2m")}


def notes(st: State, sc: dict) -> list[str]:
    out = []
    if st.wet:
        out.append("💧 важкий, вологий")
    if st.blown_frac >= sc["blown_note_frac"]:
        out.append("💨 здуває вітром")
    if st.spoiled_at and st.off_cm < 3:
        out.append("🧊 під ним наст")
    return out


def profile(sims: dict[str, Sim], t: datetime, cfg: dict, elevations: dict) -> list[dict]:
    """Траса зверху вниз у момент t."""
    sc = cfg["slope"]
    rows = []
    for e in ORDER:
        sim = sims.get(e)
        st = sim.at(t) if sim else None
        if not st or not st.known:
            continue
        rows.append({"elev": e, "name": NAMES[e], "m": elevations.get(e),
                     "piste_cm": round(st.piste_cm, 1), "off_cm": round(st.off_cm, 1),
                     "notes": notes(st, sc), "spoiled_at": st.spoiled_at})
    return rows
