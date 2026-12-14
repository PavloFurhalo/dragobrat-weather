from datetime import timedelta

import pytest

from src import scoring, slope
from src.scoring import day_metrics, interp_curve, score_day

from .conftest import TODAY, dt, make_hourly, rain, setv

D = TODAY
D1 = D - timedelta(days=1)
D2 = D - timedelta(days=2)


def run(h, cfg, day=D):
    slope.add_snow_cm(h, cfg)   # як у справжньому запуску: «справжні» см з морозу на кожній висоті
    m = day_metrics(h, day, cfg)
    assert m is not None
    return m, score_day(m, cfg)


# ───────────── ПУХЛЯК: крива ─────────────

@pytest.mark.parametrize("cm,expected", [(0, 0), (2.5, 1.5), (5, 3), (7.5, 4), (10, 5), (15, 6.25), (20, 7.5),
                                         (30, 9), (40, 10), (60, 10)])
def test_powder_curve(cfg, cm, expected):
    assert interp_curve(cm, cfg["thresholds"]["powder"]["curve"]) == pytest.approx(expected)


# ───────────── BLUEBIRD ─────────────

def test_bluebird_day(cfg):
    h = make_hourly()
    setv(h, "snowfall", dt(D1, 20), dt(D, 6), 1.5)          # 15 «модельних» см уночі (~21 мм води)
    m, s = run(h, cfg)
    # 21.4 мм × SLR (14 при −8° на середині, 14.65 при −9.3° на верху) / 10 → 30 і 31.4 см
    assert m["fresh_cm"] == pytest.approx(30.7, abs=0.05)
    assert m["snow_36h_cm"] == pytest.approx(30.7, abs=0.05)
    assert m["snow_48h_w_cm"] == pytest.approx(15)
    assert s["bluebird"] is True
    assert s["powder"] == pytest.approx(9.07, abs=0.05)
    assert s["sun"] >= 9
    assert s["label"] == "ТОП" and s["overall"] >= 8
    assert any(f["code"] == "bluebird" for f in s["flags"])
    assert m["avalanche"]["name"] == "помірний"  # 15 см за 48 год, без вітру


@pytest.mark.parametrize("change", ["cloud", "gust", "warm", "little_snow"])
def test_bluebird_breaks(cfg, change):
    h = make_hourly()
    setv(h, "snowfall", dt(D1, 20), dt(D, 6), 1.5)
    if change == "cloud":
        setv(h, "cloud_cover", dt(D, 0), dt(D, 23), 60)
    elif change == "gust":
        setv(h, "wind_gusts_10m", dt(D, 9), dt(D, 17), 35)
    elif change == "warm":
        setv(h, "temperature_2m", dt(D, 12), dt(D, 14), -1.0)
    else:
        setv(h, "snowfall", dt(D1, 20), dt(D, 6), 0.5)  # 5 см
    _, s = run(h, cfg)
    assert s["bluebird"] is False


# ───────────── Відлига + наст ─────────────

def _thaw_then_frost(h):
    setv(h, "temperature_2m", dt(D2, 10), dt(D2, 16), 4.0, per_elev_dt=True)   # +4 на середині
    setv(h, "temperature_2m", dt(D2, 16), dt(D, 23), -6.0, per_elev_dt=True)   # потім мороз


def test_thaw_flag_on_warm_day(cfg):
    h = make_hourly()
    _thaw_then_frost(h)
    m, s = run(h, cfg, D2)
    assert m["thaw"] is True
    assert any(f["code"] == "thaw" for f in s["flags"])


def test_crust_caps_powder(cfg):
    h = make_hourly()
    _thaw_then_frost(h)
    setv(h, "snowfall", dt(D, 1), dt(D, 8), 1.0)    # 7 см свіжого
    m, s = run(h, cfg)
    assert m["crust"] is True
    assert m["thaw"] is False
    assert interp_curve(7, cfg["thresholds"]["powder"]["curve"]) > 3
    assert s["powder"] == pytest.approx(3.0)
    assert any(f["code"] == "crust" for f in s["flags"])


def test_crust_not_capped_with_lots_of_fresh_snow(cfg):
    h = make_hourly()
    _thaw_then_frost(h)
    setv(h, "snowfall", dt(D, 0), dt(D, 8), 1.5)    # 12 см
    m, s = run(h, cfg)
    assert m["crust"] is True
    assert s["powder"] > 3


def test_rain_then_frost_is_crust(cfg):
    h = make_hourly()
    rain(h, dt(D2, 3), dt(D2, 6), 1.0)
    _, s = run(h, cfg)
    assert any(f["code"] == "crust" for f in s["flags"])


def test_cold_precipitation_is_snow_not_rain(cfg):
    # Open-Meteo віддав «rain» при −8° (сітка моделі нижча й тепліша) — на схилі це сніг, а не дощ/наст
    h = make_hourly()
    setv(h, "precipitation", dt(D2, 3), dt(D2, 6), 1.0, elevs=("mid",))
    setv(h, "rain", dt(D2, 3), dt(D2, 6), 1.0, elevs=("mid",))
    m, s = run(h, cfg)
    assert not any(f["code"] == "crust" for f in s["flags"])
    assert (m["rain_day_mm"] or 0) == 0


def test_no_crust_without_frost_after(cfg):
    h = make_hourly()
    setv(h, "temperature_2m", dt(D2, 0), dt(D, 23), 3.0, per_elev_dt=True)  # тепло без перерви (+1.7 на верху)
    m, _ = run(h, cfg)
    assert m["crust"] is False
    assert m["thaw"] is True


def test_wet_snow_penalty(cfg):
    h = make_hourly()
    setv(h, "snowfall", dt(D, 0), dt(D, 10), 1.0)    # 10 см
    setv(h, "temperature_2m", dt(D, 0), dt(D, 10), 0.5, elevs=("mid",))
    m, s = run(h, cfg)
    assert m["wet_snow"] is True
    pw = cfg["thresholds"]["powder"]
    # на середині +0.5° — сніг щільний (SLR ~7.7), на верху −9.3° — пухкий
    assert m["fresh_cm"] == pytest.approx((10.95 + 20.93) / 2, abs=0.05)
    assert s["powder"] == pytest.approx(interp_curve(m["fresh_cm"], pw["curve"]) - pw["wet_snow_penalty"], abs=0.05)


def test_rain_penalty_on_powder(cfg):
    h = make_hourly()
    setv(h, "snowfall", dt(D, 0), dt(D, 10), 1.0)
    rain(h, dt(D, 2), dt(D, 4), 0.5)
    m, s = run(h, cfg)
    assert m["rain_fresh_mm"] >= 1.0   # при +2° і сніг із цих годин стає дощем
    pw = cfg["thresholds"]["powder"]
    # дощ на сніг, потім мороз — ще й НАСТ: оцінка не вище powder_cap
    cap = cfg["thresholds"]["crust"]["powder_cap"]
    assert m["crust"] is True
    assert s["powder"] == pytest.approx(min(cap, interp_curve(m["fresh_cm"], pw["curve"]) - pw["rain_penalty"]), abs=0.05)


def test_inversion_freezing_level_is_not_thaw(cfg):
    h = make_hourly()
    setv(h, "freezing_level_height", dt(D, 0), dt(D, 24), 2500.0)  # тепло вгорі, на схилі −9
    m, _ = run(h, cfg)
    assert m["fl_max_m"] == 2500
    assert m["thaw"] is False


def test_freezing_level_above_top_with_mild_top_is_thaw(cfg):
    h = make_hourly()
    setv(h, "freezing_level_height", dt(D, 0), dt(D, 24), 2200.0)
    setv(h, "temperature_2m", dt(D, 11), dt(D, 15), -0.5, elevs=("top",))
    m, _ = run(h, cfg)
    assert m["thaw"] is True


# ───────────── Вітер / безпека ─────────────

def test_storm_wind(cfg):
    h = make_hourly()
    setv(h, "wind_gusts_10m", dt(D, 9), dt(D, 17), 75.0)
    _, s = run(h, cfg)
    assert s["safety"] <= 2
    assert s["overall"] <= 4
    assert s["label"] == "Не їдь"
    assert any(f["code"] == "wind_stop" for f in s["flags"])
    assert any("підйомники" in w for w in s["why"]["safety"])


def test_safety_cap_limits_overall_even_on_powder_day(cfg):
    h = make_hourly()
    setv(h, "snowfall", dt(D1, 20), dt(D, 6), 2.5)     # 25 см
    setv(h, "wind_gusts_10m", dt(D, 9), dt(D, 17), 65.0)
    _, s = run(h, cfg)
    assert s["powder"] == 10
    assert s["overall"] <= 4


def test_moderate_wind(cfg):
    h = make_hourly()
    setv(h, "wind_gusts_10m", dt(D, 9), dt(D, 17), 50.0)
    _, s = run(h, cfg)
    assert s["safety"] == pytest.approx(7.0)
    assert any(f["code"] == "wind" for f in s["flags"])


@pytest.mark.parametrize("feel,expected", [(-20, 10.0), (-28, 8.0), (-33, 6.0)])
def test_windchill(cfg, feel, expected):
    h = make_hourly()
    setv(h, "apparent_temperature", dt(D, 9), dt(D, 17), float(feel), elevs=("top",))
    _, s = run(h, cfg)
    assert s["safety"] == pytest.approx(expected)


def test_rain_in_ski_hours_penalised(cfg):
    h = make_hourly()
    rain(h, dt(D, 10), dt(D, 13), 0.5, temp=0.8)   # біля нуля, щоб не було «відлиги» на верху
    _, s = run(h, cfg)
    assert s["safety"] == pytest.approx(10 - cfg["thresholds"]["rain_ski_penalty"])


# ───────────── Лавинний індикатор ─────────────

@pytest.mark.parametrize("snow_per_h,gust,rain,expected", [
    (0.0, 15, 0, "низький"),
    (0.5, 15, 0, "помірний"),      # 12 см
    (0.5, 50, 0, "значний"),       # 12 см + вітер
    (0.5, 15, 1, "значний"),       # 12 см + дощ на свіжий сніг
    (1.0, 15, 0, "значний"),       # 24 см
    (1.0, 50, 0, "високий"),       # 24 см + вітрові дошки
    (2.0, 15, 0, "високий"),       # 48 см
    (2.0, 50, 1, "високий"),       # не вище за «високий»
])
def test_avalanche(cfg, snow_per_h, gust, rain, expected):
    h = make_hourly()
    setv(h, "snowfall", dt(D1, 0), dt(D1, 24), snow_per_h)
    setv(h, "wind_gusts_10m", dt(D1, 12), dt(D1, 18), float(gust), elevs=("top",))
    if rain:
        globals()["rain"](h, dt(D, 6), dt(D, 7), float(rain))
    m, s = run(h, cfg)
    assert m["avalanche"]["name"] == expected
    if expected in ("значний", "високий"):
        assert any(f["code"] == "avalanche" for f in s["flags"])


def test_avalanche_rapid_warming(cfg):
    h = make_hourly()
    setv(h, "snowfall", dt(D1, 0), dt(D1, 12), 1.0)                         # 12 см
    setv(h, "temperature_2m", dt(D, 10), dt(D, 15), 0.5, elevs=("mid",))   # з −8 до +0.5
    m, _ = run(h, cfg)
    assert m["avalanche"]["name"] == "значний"
    assert any("потепління" in r for r in m["avalanche"]["reasons"])


# ───────────── Відсутні дані ─────────────

def test_missing_variables_do_not_crash(cfg):
    drop = ("cloud_cover", "cloud_cover_low", "sunshine_duration", "visibility", "wind_gusts_10m",
            "snowfall", "precipitation", "freezing_level_height", "apparent_temperature", "rain", "snow_depth",
            "weather_code")
    h = make_hourly(drop=drop)
    m, s = run(h, cfg)
    assert s["sun"] == 5.0
    assert s["powder"] == 0
    assert {"сніг", "хмарність", "пориви"} <= set(m["missing"])
    assert s["label"] in {"ТОП", "Норм", "Так собі", "Не їдь"}


def test_snow_known_from_precipitation_when_snowfall_missing(cfg):
    h = make_hourly(drop=("snowfall",))
    setv(h, "precipitation", dt(D, 0), dt(D, 5), 1.0)     # 5 мм води при морозі
    m, _ = run(h, cfg)
    assert "сніг" not in m["missing"] and m["fresh_cm"] > 6


def test_all_null_series_treated_as_missing(cfg):
    h = make_hourly()
    for e in h.data:
        h.data[e]["cloud_cover"] = [None] * len(h.times)
    m, s = run(h, cfg)
    assert m["cloud_pct"] is None
    assert 0 <= s["sun"] <= 10   # рахується з низької хмарності й сонця


def test_day_without_data_returns_none(cfg):
    h = make_hourly(days=3)
    assert day_metrics(h, TODAY + timedelta(days=10), cfg) is None


# ───────────── Впевненість ─────────────

def _pm(fresh, cloud, temp):
    return {"fresh_cm": fresh, "cloud_pct": cloud, "tmean_mid": temp}


def test_confidence_by_range(cfg):
    agree = {"a": _pm(5, 20, -8), "b": _pm(6, 25, -7), "c": _pm(5, 22, -8)}
    assert scoring.confidence(0, agree, None, cfg)["text"] == "висока"
    assert scoring.confidence(4, agree, None, cfg)["text"] == "середня"
    assert scoring.confidence(8, agree, None, cfg)["text"] == "низька"


def test_confidence_drops_with_spread(cfg):
    spread = {"a": _pm(0, 10, -8), "b": _pm(18, 90, -1)}
    ens = {"snow_p10": 0, "snow_p50": 5, "snow_p90": 20, "cloud_p10": 5, "cloud_p90": 95}
    c = scoring.confidence(1, spread, ens, cfg)
    assert c["text"] == "низька"
    assert any("снігу" in r for r in c["reasons"])
    assert any("ансамбль" in r for r in c["reasons"])


def test_confidence_single_model(cfg):
    c = scoring.confidence(0, {"a": _pm(5, 20, -8)}, None, cfg)
    assert c["text"] == "середня"
    assert any("лише 1" in r for r in c["reasons"])
