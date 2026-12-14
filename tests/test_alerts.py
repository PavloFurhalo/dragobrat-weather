from datetime import date, datetime, timedelta

import pytest

from src import alerts as al
from src.util import in_quiet_hours

from .conftest import TODAY

NOW = datetime(2026, 12, 14, 12, 30)
EVENING = datetime(2026, 12, 14, 18, 30)
LABELS = {"top": "ТОП", "ok": "Норм", "meh": "Так собі", "bad": "Не їдь"}


def mkday(i, overall=5.0, key="meh", bluebird=False, flags=(), **metrics):
    m = {"fresh_cm": 0.0, "cloud_pct": 40.0, "sun_h": 4.0, "tmin_mid": -9.0, "tmax_mid": -5.0,
         "tmin_top": -11.0, "tmax_top": -7.0, "gust_max_kmh": 20.0, "thaw": False, "snow_48h_cm": 0.0,
         "fl_max_eff_m": None, "avalanche": {"level": 0, "name": "низький", "reasons": ["—"]}}
    m.update(metrics)
    fl = [{"code": c, "icon": "•", "text": c} for c in flags]
    if bluebird:
        fl.append({"code": "bluebird", "icon": "💎", "text": "BLUEBIRD"})
    return {"date": (TODAY + timedelta(days=i)).isoformat(), "index": i, "overall": overall,
            "label": LABELS[key], "label_key": key, "bluebird": bluebird, "flags": fl, "metrics": m,
            "powder": 3.0, "sun": 5.0, "safety": 8.0, "confidence": {"text": "середня"}}


def analysis(days):
    return {"days": days, "verdict": {"text": "Найкращий день — тест."}}


def empty_state():
    return {"sent": {}, "episodes": {}, "prev_days": {}}


def kinds(alerts):
    return [a.kind for a in alerts]


def send_all(state, alerts, now=NOW):
    for a in alerts:
        al.commit(state, a, now)


# ───────────── ТОП / BLUEBIRD ─────────────

def test_top_alert_once_then_dedup(cfg):
    st = empty_state()
    a1 = analysis([mkday(0), mkday(2, 8.6, "top")])
    out = al.build_alerts(a1, st, cfg, NOW)
    assert kinds(out) == ["top"]
    assert out[0].chart and out[0].highlight == a1["days"][1]["date"]
    send_all(st, out)
    assert al.build_alerts(a1, st, cfg, NOW) == []


def test_top_alert_repeats_when_becomes_bluebird(cfg):
    st = empty_state()
    out = al.build_alerts(analysis([mkday(2, 8.6, "top")]), st, cfg, NOW)
    send_all(st, out)
    out2 = al.build_alerts(analysis([mkday(2, 9.1, "top", bluebird=True)]), st, cfg, NOW)
    assert kinds(out2) == ["top"]
    assert "BLUEBIRD" in out2[0].text


def test_day_rising_to_top_mentions_previous_label(cfg):
    st = empty_state()
    st["prev_days"] = {mkday(3)["date"]: {"label": "Норм", "overall": 6.8}}
    out = al.build_alerts(analysis([mkday(3, 8.2, "top")]), st, cfg, NOW)
    assert "Норм 6.8 → ТОП 8.2" in out[0].text


def test_top_outside_horizon_ignored(cfg):
    out = al.build_alerts(analysis([mkday(8, 9.0, "top")]), empty_state(), cfg, NOW)
    assert out == []


# ───────────── watched_dates ─────────────

def test_watched_date_flow(cfg):
    st = empty_state()
    d = mkday(4, 6.5, "ok", fresh_cm=8.0)
    cfg["watched_dates"] = [d["date"]]
    out = al.build_alerts(analysis([d]), st, cfg, NOW)
    assert kinds(out) == ["watch"] and "з'явилась" in out[0].text
    send_all(st, out)
    # дрібна зміна — тиша
    d_small = mkday(4, 7.0, "ok", fresh_cm=9.0)
    assert al.build_alerts(analysis([d_small]), st, cfg, NOW) == []
    # оцінка впала на ≥ 2 — алерт «було → стало» з поясненням
    d_drop = mkday(4, 4.2, "meh", fresh_cm=0.0, cloud_pct=95.0)
    out = al.build_alerts(analysis([d_drop]), st, cfg, NOW)
    assert kinds(out) == ["watch"]
    assert "Було: Норм 6.5" in out[0].text and "Так собі 4.2" in out[0].text
    assert "свіжий сніг: 8 см → 0 см" in out[0].text
    assert "хмарність" in out[0].text


def test_watched_label_change_with_small_delta_alerts(cfg):
    st = empty_state()
    d = mkday(4, 7.9, "ok")
    cfg["watched_dates"] = [d["date"]]
    send_all(st, al.build_alerts(analysis([d]), st, cfg, NOW))
    out = al.build_alerts(analysis([mkday(4, 8.1, "top")]), st, cfg, NOW)
    assert "watch" in kinds(out)


def test_watched_date_not_in_forecast_is_ignored(cfg):
    cfg["watched_dates"] = ["2027-02-01"]
    assert al.build_alerts(analysis([mkday(0)]), empty_state(), cfg, NOW) == []


# ───────────── Відлига: одне повідомлення на епізод ─────────────

def test_thaw_episode_dedup(cfg):
    st = empty_state()
    days = [mkday(0), mkday(1, thaw=True, tmax_top=3.0), mkday(2, thaw=True), mkday(3)]
    out = al.build_alerts(analysis(days), st, cfg, NOW)
    assert kinds(out) == ["thaw"]
    assert "+3°" in out[0].text
    send_all(st, out)
    # прогноз зсунувся на день — той самий епізод
    shifted = [mkday(0), mkday(1), mkday(2, thaw=True), mkday(3, thaw=True)]
    al.refresh_episodes(st, analysis(shifted), cfg)
    assert al.build_alerts(analysis(shifted), st, cfg, NOW) == []
    assert st["episodes"]["thaw"][0]["end"] == shifted[3]["date"]


def test_thaw_new_separate_episode_alerts(cfg):
    st = empty_state()
    send_all(st, al.build_alerts(analysis([mkday(0, thaw=True), mkday(1), mkday(2), mkday(3)]), st, cfg, NOW))
    out = al.build_alerts(analysis([mkday(0, thaw=True), mkday(1), mkday(2), mkday(3, thaw=True)]), st, cfg, NOW)
    assert kinds(out) == ["thaw"]


def test_thaw_beyond_5_days_ignored(cfg):
    assert al.build_alerts(analysis([mkday(6, thaw=True)]), empty_state(), cfg, NOW) == []


# ───────────── Вітер ─────────────

def test_wind_alert_once(cfg):
    st = empty_state()
    days = [mkday(1, 2.0, "bad", gust_max_kmh=72.0)]
    out = al.build_alerts(analysis(days), st, cfg, NOW)
    assert kinds(out) == ["wind"] and "72 км/год" in out[0].text
    send_all(st, out)
    assert al.build_alerts(analysis(days), st, cfg, NOW) == []


def test_wind_below_threshold_no_alert(cfg):
    assert al.build_alerts(analysis([mkday(1, gust_max_kmh=59.0)]), empty_state(), cfg, NOW) == []


# ───────────── Великий снігопад + лавини ─────────────

def test_big_snow_with_avalanche(cfg):
    st = empty_state()
    av = {"level": 2, "name": "значний", "reasons": ["25 см снігу за 48 год"]}
    days = [mkday(1, snow_48h_cm=25.0, avalanche=av), mkday(2, snow_48h_cm=22.0, avalanche=av)]
    out = al.build_alerts(analysis(days), st, cfg, NOW)
    assert kinds(out) == ["snow"]
    assert "значний" in out[0].text and "112" in out[0].text and "не офіційний" in out[0].text
    send_all(st, out)
    assert al.build_alerts(analysis(days), st, cfg, NOW) == []


# ───────────── Дайджест ─────────────

def test_digest_evening_once(cfg):
    st = empty_state()
    days = [mkday(0, 5.0), mkday(1, 7.0, "ok"), mkday(2, 6.1, "ok"), mkday(3, 3.0, "bad")]
    assert al.build_alerts(analysis(days), st, cfg, NOW) == []          # 12:30 — ще рано
    out = al.build_alerts(analysis(days), st, cfg, EVENING)
    assert kinds(out) == ["digest"]
    assert out[0].text.index(days[1]["date"][8:10]) < out[0].text.index(days[2]["date"][8:10])
    send_all(st, out, EVENING)
    assert al.build_alerts(analysis(days), st, cfg, EVENING + timedelta(minutes=30)) == []


def test_digest_disabled(cfg):
    cfg["notifications"]["daily_digest"] = False
    assert al.build_alerts(analysis([mkday(0)]), empty_state(), cfg, EVENING) == []


# ───────────── Збій, порядок, чистка ─────────────

def test_failure_alert_once_per_day():
    st = empty_state()
    a = al.failure_alert(st, NOW, "HTTP 502", "2026-12-14T06:30")
    assert a and "502" in a.text
    al.commit(st, a, NOW)
    assert al.failure_alert(st, NOW + timedelta(hours=6), "HTTP 502", None) is None
    assert al.failure_alert(st, NOW + timedelta(days=1), "HTTP 502", None) is not None


def test_priority_order(cfg):
    av = {"level": 3, "name": "високий", "reasons": ["x"]}
    days = [mkday(0, 9.0, "top"), mkday(1, 2.0, "bad", gust_max_kmh=70.0, snow_48h_cm=30.0, avalanche=av)]
    out = al.build_alerts(analysis(days), empty_state(), cfg, EVENING)
    assert kinds(out) == ["snow", "wind", "top", "digest"]


def test_prune_and_link(cfg):
    st = empty_state()
    st["sent"] = {"top:2026-12-01": {"at": "x", "fp": {}}, "top:2026-12-14": {"at": "x", "fp": {}}}
    st["episodes"] = {"thaw": [{"start": "2026-12-01", "end": "2026-12-02"}]}
    st["prev_days"] = {"2026-12-01": {}, "2026-12-15": {}}
    al.prune(st, TODAY)
    assert list(st["sent"]) == ["top:2026-12-14"]
    assert st["episodes"]["thaw"] == []
    assert list(st["prev_days"]) == ["2026-12-15"]
    assert 'href="https://x.github.io/r/"' in al.with_link("t", "https://x.github.io/r/")
    assert al.with_link("t", "") == "t"


def test_html_is_escaped(cfg):
    st = empty_state()
    a = al.failure_alert(st, NOW, "<b>boom</b> & co", None)
    assert "&lt;b&gt;boom&lt;/b&gt; &amp; co" in a.text


@pytest.mark.parametrize("hm,quiet", [("23:00", True), ("23:30", True), ("03:00", True), ("07:29", True),
                                      ("07:30", False), ("12:30", False), ("18:30", False), ("22:59", False)])
def test_quiet_hours(cfg, hm, quiet):
    h, m = map(int, hm.split(":"))
    assert in_quiet_hours(datetime(2026, 12, 14, h, m), cfg) is quiet
