"""Модель пухляку на трасі зверху вниз (src/slope.py)."""
from datetime import timedelta

import pytest

from src import slope

from .conftest import TODAY, dt, make_hourly, setv

D = TODAY - timedelta(days=1)


def cold(h, temp=-10.0):
    setv(h, "temperature_2m", dt(D - timedelta(days=4)), dt(TODAY + timedelta(days=5)), temp)


def snow(h, start, hours, mm=1.0):
    setv(h, "precipitation", start, start + timedelta(hours=hours), mm)


def test_wet_bulb_and_snow_fraction(cfg):
    sc = cfg["slope"]
    assert slope.wet_bulb(0.0, 100) == pytest.approx(0.0, abs=0.4)
    assert slope.wet_bulb(5.0, 40) < 1.5
    assert slope.snow_fraction(-5, 80, sc) == 1.0
    assert slope.snow_fraction(5, 95, sc) == 0.0
    assert 0 < slope.snow_fraction(1.0, 100, sc) < 1
    # сухе повітря: +2° ще може бути снігом (Tw < 0)
    assert slope.snow_fraction(2.0, 40, sc) == 1.0


def test_cold_snow_is_fluffier(cfg):
    sc = cfg["slope"]
    assert slope.slr(-10, 5, sc) > slope.slr(-2, 5, sc) > slope.slr(0.5, 5, sc)
    assert slope.slr(-10, 60, sc) < slope.slr(-10, 5, sc)          # вітер ламає сніжинки


def test_new_snow_from_water_and_frost(cfg):
    h = make_hourly()
    cold(h)
    snow(h, dt(D, 0), 10)                                         # 10 мм води при −10°
    assert slope.new_snow_cm(h, "mid", dt(D, 0) - timedelta(hours=1), dt(D, 12), cfg["slope"]) == pytest.approx(15.0, abs=0.1)
    sims = slope.simulate_all(h, cfg)
    s10 = sims["mid"].at(dt(D, 10)).off_cm
    assert 13 < s10 < 15                                          # трохи осів, поки падав
    s58 = sims["mid"].at(dt(D, 58)).off_cm
    assert 0.6 * s10 < s58 < s10                                  # осідає, але не зникає
    s100 = sims["mid"].at(dt(D, 0) + timedelta(hours=100)).off_cm
    assert 0 < s100 < 0.75 * s58                                  # після 72 год поступово «злежується»
    assert sims["mid"].at(dt(D, 0) + timedelta(hours=154)).off_cm == 0   # за 144 год — уже не пухляк


def test_wind_blows_snow_off_the_top(cfg):
    h = make_hourly()
    cold(h)
    snow(h, dt(D, 0), 10)
    setv(h, "wind_speed_10m", dt(D, 0), dt(D, 20), 40.0)
    sims = slope.simulate_all(h, cfg)
    top, mid, low = (sims[e].at(dt(D, 20)).off_cm for e in ("top", "mid", "low"))
    assert top < mid < low
    assert "💨 здуває вітром" in slope.notes(sims["top"].at(dt(D, 20)), cfg["slope"])


def test_thaw_at_bottom_only(cfg):
    h = make_hourly()
    cold(h)
    snow(h, dt(D, 0), 10)
    setv(h, "temperature_2m", dt(D, 13), dt(D, 15), 3.0, elevs=("low",))
    sims = slope.simulate_all(h, cfg)
    low = sims["low"].at(dt(D, 16))
    assert low.off_cm == 0 and low.spoiled_at == dt(D, 14)
    assert sims["top"].at(dt(D, 16)).off_cm > 12


def test_groomer_packs_the_piste(cfg):
    h = make_hourly()
    cold(h)
    snow(h, dt(D, 17), 4)                       # 17–20 год — до ратрака (22:00)
    st = slope.simulate_all(h, cfg)["mid"].at(dt(TODAY, 9))
    assert st.piste_cm == 0 and st.off_cm > 4
    snow(h, dt(D, 23), 4)                       # 23–02 год — після ратрака
    st = slope.simulate_all(h, cfg)["mid"].at(dt(TODAY, 9))
    assert st.piste_cm > 4 and st.off_cm > st.piste_cm


def test_rain_is_not_snow(cfg):
    h = make_hourly()
    setv(h, "temperature_2m", dt(D, 0), dt(D, 12), 4.0)
    setv(h, "relative_humidity_2m", dt(D, 0), dt(D, 12), 95.0)
    snow(h, dt(D, 0), 10)
    assert slope.new_snow_cm(h, "mid", dt(D, 0), dt(D, 12), cfg["slope"]) == 0
    st = slope.simulate_all(h, cfg)["mid"].at(dt(D, 12))
    assert st.off_cm == 0 and st.spoiled_at is not None


def test_missing_hours_are_unknown(cfg):
    h = make_hourly()
    setv(h, "temperature_2m", dt(TODAY, 0), dt(TODAY + timedelta(days=4)), None)
    sims = slope.simulate_all(h, cfg)
    assert sims["mid"].at(dt(TODAY, 9)).known is False
    assert slope.profile(sims, dt(TODAY, 9), cfg, cfg["elevations"]) == []


# ───── регресії з рецензії ─────

def test_snowing_at_plus_one_is_not_a_thaw(cfg):
    h = make_hourly()
    cold(h, 1.5)
    setv(h, "relative_humidity_2m", dt(D - timedelta(days=4)), dt(TODAY + timedelta(days=5)), 75.0)
    snow(h, dt(D, 0), 12, 2.0)            # +1.5°, сухе повітря — мокрий термометр < 0: це сніг
    st = slope.simulate_all(h, cfg)["mid"].at(dt(D, 12))
    # сухі теплі години ДО снігопаду — справжня відлига; під час снігопаду — ні
    assert st.off_cm > 10 and st.spoiled_at < dt(D, 0)


def test_one_warm_dry_hour_does_not_wipe_powder(cfg):
    h = make_hourly()
    cold(h)
    snow(h, dt(D, 0), 10)
    setv(h, "temperature_2m", dt(D, 13), dt(D, 14), 1.2)
    assert slope.simulate_all(h, cfg)["mid"].at(dt(D, 16)).off_cm > 12


def test_heavier_wet_snowfall_gives_more_powder(cfg):
    out = []
    for mm in (2.0, 3.0):
        h = make_hourly()
        cold(h, 0.3)
        setv(h, "relative_humidity_2m", dt(D - timedelta(days=4)), dt(TODAY + timedelta(days=5)), 100.0)
        snow(h, dt(D, 0), 12, mm)
        out.append(slope.simulate_all(h, cfg)["mid"].at(dt(D, 12)).off_cm)
    assert out[1] > out[0] > 10


def test_wind_takes_from_the_surface_not_the_whole_pack(cfg):
    h = make_hourly()
    cold(h, -8.0)
    snow(h, dt(D - timedelta(days=1), 9), 24, 1.5)                       # ~70 см
    setv(h, "wind_speed_10m", dt(D, 9), dt(D + timedelta(days=1), 9), 35.0)  # потім доба вітру
    windy = slope.simulate_all(h, cfg)["mid"].at(dt(D + timedelta(days=1), 9)).off_cm
    setv(h, "wind_speed_10m", dt(D, 9), dt(D + timedelta(days=1), 9), 5.0)
    calm = slope.simulate_all(h, cfg)["mid"].at(dt(D + timedelta(days=1), 9)).off_cm
    assert 0 < calm - windy < 10                                         # вітер зриває верхні см, а не −60 % товщі


def test_snow_in_the_groom_hour_is_groomed(cfg):
    h = make_hourly()
    cold(h)
    snow(h, dt(D, 22), 1, 3.0)                    # мітка 22:00 = сніг за 21–22 год, до ратрака
    assert slope.simulate_all(h, cfg)["mid"].at(dt(TODAY, 9)).piste_cm == 0


def test_wet_bulb_at_altitude_is_psychrometric():
    # біля нуля формула Стулла занижувала Tw на 0.4–0.7°; на 1500 м (≈850 гПа)
    assert slope.wet_bulb(2.0, 80, slope.pressure_hpa(1500)) == pytest.approx(0.65, abs=0.1)
