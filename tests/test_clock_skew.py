"""Midnight clock-skew tests (#21), with a fake clock and a fake portal. No network needed.

The fake portal behaves like the real one: it checks the LocalName header (and any
encrypted body) against the key for *its own* day, answers a wrong key with
HTTP 200 and an empty body, and always sends its own time in the Date header.
"""

import base64
import json
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime

import pytest

import pyjiit.wrapper as wrapper
from pyjiit.clock import IST, PortalClock
from pyjiit.encryption import decrypt, deserialize_payload
from pyjiit.exceptions import APIError
from pyjiit.utils import generate_date_seq
from pyjiit.wrapper import Webportal, WebportalSession

# measured on 2026-12-21: the portal's Date header was ~10 min 53 s behind real time
PORTAL_SLOW_BY = timedelta(minutes=10, seconds=53)


class FakeResponse:
    def __init__(self, body: bytes, date: datetime, status_code: int = 200):
        self.content = body
        self.status_code = status_code
        self.text = body.decode()
        self.headers = {"Date": format_datetime(date.astimezone(timezone.utc), usegmt=True)}

    def json(self):
        return json.loads(self.content)


class FakePortal:
    """Accepts a request only if it was keyed to the portal's own (slow) day."""

    def __init__(self, machine_now: datetime, slow_by: timedelta = PORTAL_SLOW_BY):
        self.machine_now = machine_now
        self.slow_by = slow_by
        self.calls = []

    def now(self) -> datetime:
        return self.machine_now - self.slow_by

    def accepts(self, kwargs) -> bool:
        portal_day = self.now().astimezone(IST)
        try:
            local_name = decrypt(base64.b64decode(kwargs["headers"]["LocalName"]), portal_day).decode()
        except (ValueError, KeyError, UnicodeDecodeError):
            return False
        if generate_date_seq(portal_day) not in local_name:
            return False
        body = kwargs.get("json", kwargs.get("data"))
        if isinstance(body, str):  # encrypted payloads must use the same day's key
            try:
                deserialize_payload(body, portal_day)
            except (ValueError, UnicodeDecodeError):
                return False
        return True

    def request(self, method, url, **kwargs):
        self.calls.append(kwargs)
        if not self.accepts(kwargs):
            return FakeResponse(b"", self.now())
        body = json.dumps({"status": {"responseStatus": "Success"}, "response": {"ok": True}})
        return FakeResponse(body.encode(), self.now())


def ist(*args) -> datetime:
    return datetime(*args, tzinfo=IST)


def make_portal(monkeypatch, machine_now: datetime):
    portal = FakePortal(machine_now)
    monkeypatch.setattr(
        wrapper.requests.Session,
        "request",
        lambda self, method, url, **kwargs: portal.request(method, url, **kwargs),
    )
    webportal = Webportal(clock=PortalClock(system=lambda: portal.machine_now))
    return portal, webportal


def fake_session() -> WebportalSession:
    session = WebportalSession.__new__(WebportalSession)  # skip parsing a real login response
    session.token = "tok"
    session.instituteid = "INST"
    session.memberid = "MEM"
    session.clientid = "CLI"
    session.membertype = "S"
    return session


class TestPortalClock:
    def test_skew_comes_from_the_date_header(self):
        machine = ist(2026, 12, 21, 13, 0, 0)
        clock = PortalClock(system=lambda: machine)
        clock.observe("Mon, 21 Dec 2026 07:19:07 GMT")  # 12:49:07 IST
        assert clock.skew == -PORTAL_SLOW_BY
        assert clock.now_ist() == ist(2026, 12, 21, 12, 49, 7)

    @pytest.mark.parametrize("header", [None, "", "not a date", "Mon, 99 Foo 2026 99:99:99 GMT"])
    def test_bad_date_headers_are_ignored(self, header):
        clock = PortalClock(system=lambda: ist(2026, 12, 21, 13, 0, 0))
        clock.skew = timedelta(seconds=-5)
        clock.observe(header)
        assert clock.skew == timedelta(seconds=-5)

    def test_date_seq_is_in_ist(self):
        # 19:00 UTC on the 20th is already 00:30 IST on the 21st
        clock = PortalClock(system=lambda: datetime(2026, 12, 20, 19, 0, tzinfo=timezone.utc))
        assert clock.date_seq() == generate_date_seq(ist(2026, 12, 21))


class TestMidnightRetry:
    """Machine: 00:05 IST on the 21st. Portal (10 min 53 s slow): 23:54 IST on the 20th."""

    MIDNIGHT = ist(2026, 12, 21, 0, 5, 0)

    def test_unauthenticated_get_retries_once_with_the_portals_day(self, monkeypatch):
        portal, webportal = make_portal(monkeypatch, self.MIDNIGHT)

        resp = webportal._Webportal__hit("GET", "https://portal.test/x")

        assert resp["response"] == {"ok": True}
        assert len(portal.calls) == 2  # wrong day, then the portal's day
        assert webportal.clock.skew == -PORTAL_SLOW_BY
        assert webportal.clock.date_seq() == generate_date_seq(ist(2026, 12, 20))

    def test_encrypted_payload_is_re_encrypted_on_retry(self, monkeypatch):
        portal, webportal = make_portal(monkeypatch, self.MIDNIGHT)
        webportal.session = fake_session()

        semesters = webportal.get_registered_semesters.__wrapped__  # skip the decorator's own checks
        with pytest.raises(KeyError):  # the fake portal's reply has no "registrations"; reaching it means success
            semesters(webportal)

        first, second = portal.calls
        assert first["json"] != second["json"]  # body rebuilt for the retry
        assert deserialize_payload(second["json"], ist(2026, 12, 20)) == {"instituteid": "INST", "studentid": "MEM"}
        assert second["headers"]["Authorization"] == "Bearer tok"

    def test_once_the_skew_is_known_there_is_no_retry(self, monkeypatch):
        portal, webportal = make_portal(monkeypatch, self.MIDNIGHT)
        webportal._Webportal__hit("GET", "https://portal.test/x")
        portal.calls.clear()

        webportal._Webportal__hit("GET", "https://portal.test/x")
        assert len(portal.calls) == 1

    def test_retries_only_once(self, monkeypatch):
        portal, webportal = make_portal(monkeypatch, self.MIDNIGHT)
        webportal.retry_delays = ()  # isolate the midnight retry from empty-response retries
        monkeypatch.setattr(portal, "accepts", lambda kwargs: False)  # portal never answers

        with pytest.raises(APIError, match="empty response"):
            webportal._Webportal__hit("GET", "https://portal.test/x")
        assert len(portal.calls) == 2

    def test_empty_answer_midday_is_not_retried(self, monkeypatch):
        # same day on both clocks, so a retry wouldn't change anything
        portal, webportal = make_portal(monkeypatch, ist(2026, 12, 21, 13, 0, 0))
        webportal.retry_delays = ()  # isolate the midnight retry from empty-response retries
        monkeypatch.setattr(portal, "accepts", lambda kwargs: False)

        with pytest.raises(APIError, match="empty response"):
            webportal._Webportal__hit("GET", "https://portal.test/x")
        assert len(portal.calls) == 1

    def test_without_the_fix_midnight_fails(self, monkeypatch):
        """Sanity check of the fake portal: the machine's own date is rejected around midnight."""
        portal = FakePortal(self.MIDNIGHT)
        from pyjiit.encryption import generate_local_name

        reply = portal.request("GET", "x", headers={"LocalName": generate_local_name(self.MIDNIGHT)})
        assert reply.content == b""


class TestEncryptionDates:
    def test_local_name_is_encrypted_with_the_given_days_key(self):
        from pyjiit.encryption import generate_local_name

        day = ist(2026, 12, 20)
        plain = decrypt(base64.b64decode(generate_local_name(day)), day).decode()
        assert generate_date_seq(day) in plain
