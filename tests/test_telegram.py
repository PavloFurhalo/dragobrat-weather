from src.telegram import Telegram


class Resp:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._b = body if body is not None else {"ok": True}
        self.headers = {"content-type": "application/json"}
        self.text = str(self._b)

    def json(self):
        return self._b


class Sess:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def post(self, url, data=None, files=None, timeout=None):
        self.calls.append((url.rsplit("/", 1)[-1], data, bool(files)))
        return self.responses.pop(0) if self.responses else Resp()


def test_disabled_without_env(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    assert not Telegram.from_env().enabled


def test_short_text_with_photo_is_caption(tmp_path):
    png = tmp_path / "a.png"
    png.write_bytes(b"\x89PNG")
    s = Sess([Resp()])
    assert Telegram("t", "c", s, sleep=lambda x: None).send("<b>hi</b>", png)
    assert [c[0] for c in s.calls] == ["sendPhoto"]
    assert s.calls[0][1]["parse_mode"] == "HTML"


def test_long_text_goes_after_photo(tmp_path):
    png = tmp_path / "a.png"
    png.write_bytes(b"\x89PNG")
    s = Sess([Resp(), Resp()])
    assert Telegram("t", "c", s, sleep=lambda x: None).send("x" * 1500, png)
    assert [c[0] for c in s.calls] == ["sendPhoto", "sendMessage"]


def test_rate_limit_retry():
    waits = []
    s = Sess([Resp(429, {"ok": False, "parameters": {"retry_after": 3}}), Resp()])
    assert Telegram("t", "c", s, sleep=waits.append).send_message("hi")
    assert waits == [3] and len(s.calls) == 2


def test_bad_request_fails_without_retry():
    s = Sess([Resp(400, {"ok": False, "description": "chat not found"})])
    assert not Telegram("t", "c", s, sleep=lambda x: None).send_message("hi")
    assert len(s.calls) == 1
