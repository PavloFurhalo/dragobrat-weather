"""Наскрізні тести: analyze → сайт → main (dry-run, збій API, тихі години, дедуплікація)."""
import json
from datetime import datetime, timedelta

import pytest

from src import main as main_mod
from src.analyze import analyze, build_hourly
from src.fetch import FetchError
from src.site import build_site

from .conftest import TEST_CONFIG, TODAY, dt, make_raw, setv

NOW = datetime(2026, 12, 14, 18, 40)


def bluebird_mutation(model, h):
    d = TODAY + timedelta(days=2)
    setv(h, "snowfall", dt(d - timedelta(days=1), 20), dt(d, 6), 1.5)
    if model == "dwd_icon_seamless":
        # ICON коротша: останні 3 доби — null, і немає видимості
        n = len(h.times)
        for e in h.data:
            h.data[e].pop("visibility", None)
            for var in h.data[e]:
                h.data[e][var] = h.data[e][var][: n - 72] + [None] * 72


@pytest.fixture
def raw():
    return make_raw(mutate=bluebird_mutation)


def test_consensus_handles_short_and_missing_models(cfg, raw):
    cons, per_model, fl_est = build_hourly(raw, cfg)
    assert cons.has("mid", "visibility")                    # з ECMWF
    assert cons.series("mid", "temperature_2m")[-1] is not None   # ICON закінчився, ECMWF ні
    assert not fl_est                                       # ізотерма є в синтетиці


def test_freezing_level_estimated_when_missing(cfg):
    raw = make_raw(mutate=lambda m, h: [h.data[e].pop("freezing_level_height") for e in h.data])
    cons, _, fl_est = build_hourly(raw, cfg)
    assert fl_est
    # T на верху −9.3 → ізотерма ≈ 1700 − 9.3/6.5 км ≈ 270 м
    assert cons.series("mid", "freezing_level_height")[0] == pytest.approx(1700 - 9.3 * 1000 / 6.5, abs=1)


def test_analyze_finds_bluebird(cfg, raw):
    a = analyze(raw, None, cfg, NOW)
    assert len(a["days"]) == 10
    bb = [d for d in a["days"] if d["bluebird"]]
    assert bb and bb[0]["date"] == (TODAY + timedelta(days=2)).isoformat()
    assert a["verdict"]["best_date"] == bb[0]["date"]
    assert "BLUEBIRD" in a["verdict"]["text"]
    assert len(a["hourly72"]) == 72 and a["hourly72"][0]["t"] == "2026-12-14T18:00"
    assert len(a["past"]) == 3
    assert set(a["charts"]["daily"]["snow_by_model"]) == {"ECMWF IFS", "DWD ICON"}
    json.dumps(a)  # серіалізується


def test_site_builds(cfg, raw, tmp_path):
    a = analyze(raw, None, cfg, NOW)
    a["generated_at_utc"] = "2026-12-14T16:40Z"
    build_site(a, cfg, tmp_path, "https://u.github.io/r/")
    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert html.count('class="card ') == 10
    assert "BLUEBIRD" in html and "112" in html and "snih.info" in html
    assert "None" not in html and "undefined" not in html
    assert "chart.js@4.6.3" in html and 'integrity="sha384-' in html
    data = json.loads((tmp_path / "data.json").read_text(encoding="utf-8"))
    assert data["days"][0]["date"] == TODAY.isoformat()
    assert (tmp_path / "app.js").exists() and (tmp_path / "style.css").exists()


def _args(tmp_path, *extra):
    return ["--config", str(TEST_CONFIG), "--state", str(tmp_path / "state.json"), "--out", str(tmp_path / "site"),
            "--png-dir", str(tmp_path / "png"), *extra]


def _write_raw(tmp_path, raw):
    p = tmp_path / "raw.json"
    p.write_text(json.dumps({"raw": raw, "ens": None}))
    return str(p)


def test_dry_run_prints_and_does_not_touch_state(cfg, raw, tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "y")
    sent = []
    monkeypatch.setattr(main_mod.Telegram, "send", lambda self, t, p=None: sent.append(t) or True)
    (tmp_path / "state.json").write_text('{"sent": {}}')
    rc = main_mod.main(_args(tmp_path, "--dry-run", "--raw", _write_raw(tmp_path, raw), "--now", "2026-12-14T18:40"))
    assert rc == 0
    out = capsys.readouterr().out
    assert "DRY-RUN" in out and "BLUEBIRD" in out and "[digest]" in out
    assert sent == []
    assert (tmp_path / "state.json").read_text() == '{"sent": {}}'
    assert (tmp_path / "site" / "index.html").exists()
    assert list((tmp_path / "png").glob("*.png"))


def test_real_run_sends_once_and_dedups(cfg, raw, tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "y")
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    sent = []
    monkeypatch.setattr(main_mod.Telegram, "send", lambda self, t, p=None: sent.append((t, p)) or True)
    args = _args(tmp_path, "--raw", _write_raw(tmp_path, raw), "--now", "2026-12-14T18:40")
    main_mod.main(args)
    first = len(sent)
    assert first >= 2                        # BLUEBIRD + дайджест
    assert any(p for _, p in sent)           # з графіком
    st = json.loads((tmp_path / "state.json").read_text())
    assert any(k.startswith("top:") for k in st["sent"]) and st["prev_days"]
    main_mod.main(args)
    assert len(sent) == first                # повторно не шле


def test_quiet_hours_defer(cfg, raw, tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "y")
    sent = []
    monkeypatch.setattr(main_mod.Telegram, "send", lambda self, t, p=None: sent.append(t) or True)
    rawp = _write_raw(tmp_path, raw)
    main_mod.main(_args(tmp_path, "--raw", rawp, "--now", "2026-12-14T06:30"))
    assert sent == []
    assert json.loads((tmp_path / "state.json").read_text())["sent"] == {}
    main_mod.main(_args(tmp_path, "--raw", rawp, "--now", "2026-12-14T12:30"))
    assert any("BLUEBIRD" in t for t in sent)   # відкладене прийшло вдень


def test_failed_send_is_retried_next_run(cfg, raw, tmp_path, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "y")
    monkeypatch.setattr(main_mod.Telegram, "send", lambda self, t, p=None: False)
    main_mod.main(_args(tmp_path, "--raw", _write_raw(tmp_path, raw), "--now", "2026-12-14T12:30"))
    assert json.loads((tmp_path / "state.json").read_text())["sent"] == {}


def test_api_down_without_previous_site(cfg, tmp_path, monkeypatch):
    def down(*a, **k):
        raise FetchError("HTTP 503: down", 503)
    monkeypatch.setattr(main_mod, "fetch_forecast", down)
    monkeypatch.setattr(main_mod, "previous_site_data", lambda url: None)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    gh = tmp_path / "gh_out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(gh))
    assert main_mod.main(_args(tmp_path, "--now", "2026-12-14T12:30")) == 0
    assert "deploy=false" in gh.read_text() and "failure=true" in gh.read_text()
    assert not (tmp_path / "site" / "index.html").exists()


def test_api_down_uses_previous_data_and_notifies_once(cfg, raw, tmp_path, monkeypatch):
    prev = analyze(raw, None, cfg, NOW - timedelta(hours=6))
    prev["generated_at_utc"] = "2026-12-14T10:40Z"
    monkeypatch.setattr(main_mod, "fetch_forecast", lambda *a, **k: (_ for _ in ()).throw(FetchError("HTTP 502", 502)))
    monkeypatch.setattr(main_mod, "previous_site_data", lambda url: json.loads(json.dumps(prev)))
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "x")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "y")
    sent = []
    monkeypatch.setattr(main_mod.Telegram, "send", lambda self, t, p=None: sent.append(t) or True)
    for hour in ("12:30", "18:30"):
        main_mod.main(_args(tmp_path, "--now", f"2026-12-14T{hour}"))
    html = (tmp_path / "site" / "index.html").read_text(encoding="utf-8")
    assert "Дані застаріли" in html
    assert len(sent) == 1 and "Не вдалося оновити прогноз" in sent[0]


def test_corrupted_state_is_tolerated(tmp_path):
    p = tmp_path / "state.json"
    p.write_text("{not json")
    st = main_mod.load_state(p)
    assert st["sent"] == {} and st["episodes"] == {}
