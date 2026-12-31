"""HTTP layer tests: one session with a timeout, error mapping and read retries."""

import json
from datetime import datetime

import pytest
import requests

import pyjiit.wrapper as wrapper
from pyjiit.clock import IST, PortalClock
from pyjiit.exceptions import (
    APIError, AccountAPIError, EmptyResponse, Forbidden, Malformed,
    NetworkError, ServerError, ServerUnavailable, SessionExpired, Untrusted,
)
from pyjiit.wrapper import DEFAULT_TIMEOUT, Webportal


FIXED_NOW = datetime(2026, 12, 21, 13, 0, 0, tzinfo=IST)


class FakeResponse:
    def __init__(self, status_code=200, body=b"", content_type="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        if isinstance(body, str):
            body = body.encode()
        self.status_code = status_code
        self.content = body
        self.text = body.decode("utf-8", "replace")
        self.headers = {"Content-Type": content_type}

    def json(self):
        return json.loads(self.content)


class RecordingSession:
    instances = []

    def __init__(self):
        self.calls = []
        RecordingSession.instances.append(self)

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        raise AssertionError("request not stubbed")


SUCCESS = FakeResponse(200, {"status": {"responseStatus": "Success"}, "response": {"ok": True}})


def make_webportal(monkeypatch, handler):
    RecordingSession.instances = []
    monkeypatch.setattr(wrapper.requests, "Session", RecordingSession)
    webportal = Webportal(
        clock=PortalClock(system=lambda: FIXED_NOW),
        retry_delays=(0, 0),
    )
    session = webportal._http

    def request(method, url, **kwargs):
        session.calls.append((method, url, kwargs))
        return handler(method, url, kwargs)

    monkeypatch.setattr(session, "request", request)
    return webportal, session


def test_uses_one_session_with_timeout_across_requests(monkeypatch):
    webportal, session = make_webportal(monkeypatch, lambda m, u, kw: SUCCESS)
    webportal._Webportal__hit("GET", "https://portal.test/a")
    webportal._Webportal__hit("POST", "https://portal.test/b")

    assert len(RecordingSession.instances) == 1
    assert webportal._http is RecordingSession.instances[0]
    assert len(session.calls) == 2
    assert all(kwargs["timeout"] == DEFAULT_TIMEOUT for _, _, kwargs in session.calls)


def test_401_maps_to_session_expired(monkeypatch):
    webportal, _ = make_webportal(
        monkeypatch, lambda m, u, kw: FakeResponse(401, {"error": "token expired"})
    )
    with pytest.raises(SessionExpired, match="token expired"):
        webportal._Webportal__hit("POST", "https://portal.test/a")


def test_403_maps_to_forbidden(monkeypatch):
    webportal, _ = make_webportal(
        monkeypatch,
        lambda m, u, kw: FakeResponse(403, {"status": {"responseStatus": "Failure", "errors": ["bad origin"]}}),
    )
    with pytest.raises(Forbidden, match="bad origin"):
        webportal._Webportal__hit("POST", "https://portal.test/a")


def test_500_blank_maps_to_server_unavailable_and_post_reads_are_retried(monkeypatch):
    webportal, session = make_webportal(monkeypatch, lambda m, u, kw: FakeResponse(503, b""))
    with pytest.raises(ServerUnavailable) as excinfo:
        webportal._Webportal__hit("POST", "https://portal.test/a")
    assert excinfo.value.code == 503
    assert len(session.calls) == 3


def test_500_blank_with_retry_false_is_not_retried(monkeypatch):
    webportal, session = make_webportal(monkeypatch, lambda m, u, kw: FakeResponse(503, b""))
    with pytest.raises(ServerUnavailable):
        webportal._Webportal__hit("POST", "https://portal.test/a", retry=False)
    assert len(session.calls) == 1


def test_5xx_envelope_keeps_status_errors(monkeypatch):
    body = {"status": {"responseStatus": "Failure", "errors": ["upstream busy", "try later"]}}
    webportal, session = make_webportal(monkeypatch, lambda m, u, kw: FakeResponse(503, body))
    with pytest.raises(APIError, match="upstream busy; try later") as excinfo:
        webportal._Webportal__hit("POST", "https://portal.test/a")
    assert not isinstance(excinfo.value, ServerUnavailable)
    assert len(session.calls) == 1


def test_500_error_page_maps_to_server_error(monkeypatch):
    body = {"status": 500, "error": "Internal Server Error", "message": "boom", "path": "/x"}
    webportal, session = make_webportal(monkeypatch, lambda m, u, kw: FakeResponse(500, body))
    with pytest.raises(ServerError, match="boom") as excinfo:
        webportal._Webportal__hit("POST", "https://portal.test/a")
    assert excinfo.value.code == 500
    assert excinfo.value.error == "Internal Server Error"
    assert len(session.calls) == 1


def test_5xx_read_is_retried_then_succeeds(monkeypatch):
    replies = [FakeResponse(503, b""), SUCCESS]
    webportal, session = make_webportal(monkeypatch, lambda m, u, kw: replies.pop(0))
    out = webportal._Webportal__hit("GET", "https://portal.test/a")
    assert out["response"] == {"ok": True}
    assert len(session.calls) == 2


def test_5xx_post_read_with_retry_false_is_not_retried(monkeypatch):
    webportal, session = make_webportal(monkeypatch, lambda m, u, kw: FakeResponse(502, b""))
    with pytest.raises(ServerUnavailable):
        webportal._Webportal__hit("POST", "https://portal.test/a", retry=False)
    assert len(session.calls) == 1


def test_5xx_post_read_is_retried(monkeypatch):
    replies = [FakeResponse(503, b""), SUCCESS]
    webportal, session = make_webportal(monkeypatch, lambda m, u, kw: replies.pop(0))
    out = webportal._Webportal__hit("POST", "https://portal.test/a")
    assert out["response"] == {"ok": True}
    assert len(session.calls) == 2


def test_network_error_on_read_is_retried(monkeypatch):
    attempts = []

    def handler(method, url, kwargs):
        attempts.append(method)
        if len(attempts) == 1:
            raise requests.exceptions.ConnectionError("reset by peer")
        return SUCCESS

    webportal, _ = make_webportal(monkeypatch, handler)
    out = webportal._Webportal__hit("GET", "https://portal.test/a")
    assert out["response"] == {"ok": True}
    assert len(attempts) == 2


def test_network_error_on_post_read_is_retried(monkeypatch):
    attempts = []

    def handler(method, url, kwargs):
        attempts.append(method)
        if len(attempts) == 1:
            raise requests.exceptions.ConnectionError("reset by peer")
        return SUCCESS

    webportal, _ = make_webportal(monkeypatch, handler)
    out = webportal._Webportal__hit("POST", "https://portal.test/a")
    assert out["response"] == {"ok": True}
    assert len(attempts) == 2


def test_network_error_on_write_is_not_retried(monkeypatch):
    attempts = []

    def handler(method, url, kwargs):
        attempts.append(method)
        raise requests.exceptions.ConnectionError("reset by peer")

    webportal, _ = make_webportal(monkeypatch, handler)
    with pytest.raises(NetworkError):
        webportal._Webportal__hit("POST", "https://portal.test/a", retry=False)
    assert len(attempts) == 1


def test_timeout_is_not_retried(monkeypatch):
    attempts = []

    def handler(method, url, kwargs):
        attempts.append(method)
        raise requests.exceptions.Timeout("read timed out")

    webportal, _ = make_webportal(monkeypatch, handler)
    with pytest.raises(NetworkError, match="timed out"):
        webportal._Webportal__hit("GET", "https://portal.test/a")
    assert len(attempts) == 1


def test_empty_response_is_retried(monkeypatch):
    replies = [FakeResponse(200, b""), SUCCESS]
    webportal, session = make_webportal(monkeypatch, lambda m, u, kw: replies.pop(0))
    out = webportal._Webportal__hit("GET", "https://portal.test/a")
    assert out["response"] == {"ok": True}
    assert len(session.calls) == 2


def test_untrusted_ssl_error_is_not_retried(monkeypatch):
    attempts = []

    def handler(method, url, kwargs):
        attempts.append(method)
        raise requests.exceptions.SSLError("bad certificate")

    webportal, _ = make_webportal(monkeypatch, handler)
    with pytest.raises(Untrusted):
        webportal._Webportal__hit("GET", "https://portal.test/a")
    assert len(attempts) == 1


def test_empty_200_raises_empty_response(monkeypatch):
    webportal, _ = make_webportal(monkeypatch, lambda m, u, kw: FakeResponse(200, b""))
    with pytest.raises(EmptyResponse, match="empty response"):
        webportal._Webportal__hit("GET", "https://portal.test/a")


def test_malformed_json_raises_malformed(monkeypatch):
    webportal, _ = make_webportal(monkeypatch, lambda m, u, kw: FakeResponse(200, b"<html>oops</html>"))
    with pytest.raises(Malformed):
        webportal._Webportal__hit("GET", "https://portal.test/a")


def test_status_errors_are_parsed_and_account_error_is_an_api_error(monkeypatch):
    body = {
        "status": {
            "responseStatus": "Failure",
            "errors": [{"message": "NO APPROVED REQUEST FOUND"}, "second error"],
        }
    }
    webportal, session = make_webportal(monkeypatch, lambda m, u, kw: FakeResponse(200, body))
    assert issubclass(AccountAPIError, APIError)
    with pytest.raises(AccountAPIError, match="NO APPROVED REQUEST FOUND; second error"):
        webportal._Webportal__hit(
            "POST", "https://portal.test/a", exception=AccountAPIError
        )
    assert len(session.calls) == 1


def test_http_4xx_envelope_errors_are_reported(monkeypatch):
    body = {"status": {"responseStatus": "Failure", "errors": ["bad input"]}}
    webportal, _ = make_webportal(monkeypatch, lambda m, u, kw: FakeResponse(400, body))
    with pytest.raises(APIError, match="bad input"):
        webportal._Webportal__hit("POST", "https://portal.test/a")


def test_body_level_401_still_raises_session_expired(monkeypatch):
    body = {"status": 401, "error": "session is gone"}
    webportal, _ = make_webportal(monkeypatch, lambda m, u, kw: FakeResponse(200, body))
    with pytest.raises(SessionExpired, match="session is gone"):
        webportal._Webportal__hit("POST", "https://portal.test/a")


def test_download_marks_reads_whole_body_without_stream_and_retries(monkeypatch):
    replies = [FakeResponse(503, b""), FakeResponse(200, b"%PDF-1.4 body", content_type="application/pdf")]
    webportal, session = make_webportal(monkeypatch, lambda m, u, kw: replies.pop(0))
    webportal.session = object.__new__(wrapper.WebportalSession)
    webportal.session.instituteid = "INST"
    webportal.session.token = "tok"
    semester = type("Semester", (), {"registration_id": "RID", "registration_code": "RCODE"})()

    out = webportal.download_marks.__wrapped__(webportal, semester)

    assert out == b"%PDF-1.4 body"
    assert len(session.calls) == 2
    assert "stream" not in session.calls[0][2]
    assert not any("stream" in kwargs for _, _, kwargs in session.calls)


def test_login_and_password_methods_disable_retries(monkeypatch):
    seen = []

    def fake_hit(method, url, **kwargs):
        seen.append(kwargs.get("retry", True))
        if method == "POST" and "getstudent" in url:
            return {"response": {}}
        return {"response": {"rejectedData": None}}

    webportal, _ = make_webportal(monkeypatch, lambda m, u, kw: SUCCESS)
    monkeypatch.setattr(webportal, "_Webportal__hit", fake_hit)
    captcha = type("Captcha", (), {"payload": lambda self: {}})()
    with pytest.raises((KeyError, TypeError)):
        webportal.student_login("u", "p", captcha)
    webportal.session = object.__new__(wrapper.WebportalSession)
    webportal.session.membertype = "S"
    webportal.set_password("old", "new")
    assert seen == [False, False, False]
