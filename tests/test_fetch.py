import pytest
import requests

from src import fetch
from src.fetch import FetchError, parse_ensemble, parse_forecast


class FakeResp:
    def __init__(self, status, payload=None, text=""):
        self.status_code = status
        self._payload = payload
        self.text = text or str(payload)

    def json(self):
        if self._payload is None:
            raise ValueError("no json")
        return self._payload


class FakeSession:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def get(self, url, params=None, timeout=None, headers=None):
        self.calls.append(params)
        return self.handler(url, params, len(self.calls))


TIMES = ["2026-12-14T00:00", "2026-12-14T01:00"]


def loc(hourly, elev=1500):
    return {"elevation": elev, "hourly": {"time": TIMES, **hourly},
            "daily": {"time": ["2026-12-14"], "sunrise_a": ["2026-12-14T07:50"], "sunset_a": ["2026-12-14T16:20"]}}


def test_parse_multi_model_with_null_variables():
    h = {"temperature_2m_a": [-5, -6], "freezing_level_height_a": [None, None],
         "temperature_2m_b": [-4, None], "snowfall_b": [0.2, 0.1],
         "temperature_2m_c": [None, None]}
    res = parse_forecast([loc(h, 1300), loc(h, 1500), loc(h, 1700)], ["a", "b", "c"], ["low", "mid", "top"])
    assert set(res["models"]) == {"a", "b"}                      # c — лише null → відсутня
    assert "freezing_level_height" not in res["models"]["a"]["mid"]   # null-масив не додається
    assert res["models"]["b"]["top"]["snowfall"] == [0.2, 0.1]
    assert res["daily"]["models"]["a"]["sunrise"] == ["2026-12-14T07:50"]


def test_parse_single_model_without_suffix():
    res = parse_forecast([loc({"temperature_2m": [-5, -6]})] * 3, ["ecmwf_ifs"], ["low", "mid", "top"])
    assert res["models"]["ecmwf_ifs"]["mid"]["temperature_2m"] == [-5, -6]


def test_unsuffixed_multi_model_response_triggers_fallback():
    with pytest.raises(FetchError) as e:
        parse_forecast([loc({"temperature_2m": [-5, -6]})] * 3, ["a", "b"], ["low", "mid", "top"])
    assert e.value.is_client_error


def test_parse_wrong_location_count():
    with pytest.raises(FetchError):
        parse_forecast([loc({})], ["a"], ["low", "mid", "top"])


def test_parse_ensemble_groups_members_by_suffix():
    h = {"snowfall_ecmwf_ifs025_ensemble": [0, 1], "snowfall_member01_ecmwf_ifs025_ensemble": [0, 2],
         "cloud_cover_member01_ncep_gefs025": [50, 60], "cloud_cover_ncep_gefs025": [40, 70],
         "temperature_2m_member02_ncep_gefs025": [None, None]}
    res = parse_ensemble([loc(h), loc(h)], ["mid", "top"])
    mid = res["elevations"]["mid"]
    assert len(mid["ecmwf_ifs025_ensemble"]["snowfall"]) == 2
    assert len(mid["ncep_gefs025"]["cloud_cover"]) == 2
    assert "temperature_2m" not in mid["ncep_gefs025"]


def test_parse_ensemble_single_model_unsuffixed():
    res = parse_ensemble([loc({"snowfall": [0, 1], "snowfall_member01": [1, 1]})] * 2, ["mid", "top"],
                         single_model="ncep_gefs025")
    assert len(res["elevations"]["mid"]["ncep_gefs025"]["snowfall"]) == 2


def test_get_retries_then_succeeds(cfg):
    sleeps = []
    s = FakeSession(lambda u, p, n: FakeResp(502, {"reason": "bad gateway"}) if n < 3 else FakeResp(200, {"ok": 1}))
    assert fetch._get(s, "https://x/y", {}, cfg, sleep=sleeps.append) == {"ok": 1}
    assert len(s.calls) == 3 and sleeps == [3, 6]


def test_get_network_error_exhausts_retries(cfg):
    def boom(u, p, n):
        raise requests.ConnectionError("down")
    with pytest.raises(FetchError):
        fetch._get(FakeSession(boom), "https://x/y", {}, cfg, sleep=lambda s: None)


def test_get_client_error_no_retry(cfg):
    s = FakeSession(lambda u, p, n: FakeResp(400, {"error": True, "reason": "Invalid model"}))
    with pytest.raises(FetchError) as e:
        fetch._get(s, "https://x/y", {}, cfg, sleep=lambda s: None)
    assert len(s.calls) == 1 and "Invalid model" in str(e.value)


def test_fetch_forecast_falls_back_to_single_models(cfg):
    cfg["forecast"]["models"] = {"good": "Good", "bad": "Bad"}

    def handler(url, params, n):
        if "," in params["models"] or params["models"] == "bad":
            return FakeResp(400, {"error": True, "reason": "Invalid value"})
        return FakeResp(200, [loc({"temperature_2m": [-5, -6]}, e) for e in (1300, 1500, 1700)])

    s = FakeSession(handler)
    res = fetch.fetch_forecast(cfg, session=s, sleep=lambda x: None)
    assert list(res["models"]) == ["good"]
    assert "bad" in res["failed_models"]
    assert s.calls[0]["elevation"] == "1300,1500,1700"
    assert s.calls[0]["past_days"] == 3 and s.calls[0]["forecast_days"] == 10


def test_fetch_forecast_server_down_raises(cfg):
    s = FakeSession(lambda u, p, n: FakeResp(503, {"reason": "down"}))
    with pytest.raises(FetchError):
        fetch.fetch_forecast(cfg, session=s, sleep=lambda x: None)


def test_fetch_ensemble_failure_returns_none(cfg):
    s = FakeSession(lambda u, p, n: FakeResp(503, {"reason": "down"}))
    assert fetch.fetch_ensemble(cfg, session=s, sleep=lambda x: None) is None
