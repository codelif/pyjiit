import base64
import http.client
import json
import threading
from datetime import datetime

import pytest

from pyjiit import Webportal
from pyjiit import login as login_module
from pyjiit import wrapper
from pyjiit.exceptions import LoginError
from pyjiit.utils import IST
from pyjiit.login import LoginReceiver, browser_login, parse_login_response, token_expiry
from pyjiit.wrapper import WebportalSession
from urllib.parse import parse_qs, urlsplit

EXP = 1798700000


def make_token(pad=""):
    claims = json.dumps({"exp": EXP, "pad": pad}).encode()
    return f"h.{base64.urlsafe_b64encode(claims).decode().rstrip('=')}.s"


def login_response(**changes):
    """Same fields as ktjiit's LoginResponse, with made-up values."""
    fields = {
        "token": make_token(), "Username": "TEST NAME", "value": "INST1", "label": "JIIT",
        "clientid": "JAYPEE", "memberid": "MEM1", "userid": "USER1", "enrollmentno": "E1",
        "name": "TEST NAME", "membertype": "S",
    }
    fields.update(changes)
    return {"status": {"responseStatus": "Success", "errors": None}, "response": fields}


def post(receiver, body, key=None, host=None, path="/login"):
    conn = http.client.HTTPConnection("127.0.0.1", receiver.port, timeout=5)
    body = body if isinstance(body, bytes) else json.dumps(body).encode()
    conn.request("POST", path, body, {
        "X-Pyjiit-Key": receiver.key if key is None else key,
        "Host": host or f"127.0.0.1:{receiver.port}",
    })
    resp = conn.getresponse()
    return resp.status, resp.read().decode()


@pytest.mark.parametrize("wrap", [
    lambda r: r,
    lambda r: r["response"],
    lambda r: {**r, "response": {"regdata": r["response"]}},
    json.dumps,
    lambda r: json.dumps(r).encode(),
], ids=["envelope", "fields", "regdata", "text", "bytes"])
def test_portal_from_login_response(wrap):
    session = Webportal.from_login_response(wrap(login_response())).session

    assert (session.instituteid, session.institute) == ("INST1", "JIIT")
    assert (session.memberid, session.userid) == ("MEM1", "USER1")
    assert (session.clientid, session.membertype) == ("JAYPEE", "S")
    assert session.name == "TEST NAME"
    assert session.expiry == datetime.fromtimestamp(EXP)
    assert session.get_headers()["Authorization"] == f"Bearer {session.token}"


def test_google_session_can_be_saved_and_restored():
    now = datetime(2026, 12, 31, 10, 30, tzinfo=IST)
    session = WebportalSession.from_login_response(login_response(), now)
    saved = json.loads(json.dumps(session.to_dict()))

    assert saved["username"] == "TEST NAME"
    assert saved["enrollmentNo"] == "E1"
    assert saved["tokenDate"] == "Thu Dec 31 2026 10:30:00 GMT+0530 (India Standard Time)"
    assert saved["obtainedAt"] == int(now.timestamp() * 1000)
    assert (saved["instituteId"], saved["memberId"]) == ("INST1", "MEM1")
    assert WebportalSession.from_dict(saved).to_dict() == saved


def test_saving_works_without_the_optional_fields():
    fields = login_response()["response"]
    needed = {key: fields[key] for key in ("token", "value", "memberid")}
    saved = WebportalSession.from_login_response(needed).to_dict()
    assert saved["name"] == saved["enrollmentNo"] == ""


@pytest.mark.parametrize("response, message", [
    ("not json", "not valid JSON"),
    ([], "not a JSON object"),
    ({"status": {"responseStatus": "Failure", "errors": ["no such user"]}, "response": {}}, "no such user"),
    ({"status": {"responseStatus": "Success"}, "response": None}, "no login fields"),
    (login_response(token=""), "no token"),
    (login_response(value=None, memberid=""), "no value, memberid"),
])
def test_bad_login_responses(response, message):
    with pytest.raises(LoginError, match=message):
        parse_login_response(response)


def test_token_expiry_for_every_padding_length():
    tokens = [make_token("x" * n) for n in range(4)]
    assert {len(t.split(".")[1]) % 4 for t in tokens} >= {0, 2, 3}
    assert all(token_expiry(t) == datetime.fromtimestamp(EXP) for t in tokens)


@pytest.mark.parametrize("token", ["", "abc", "a.b.c", "a.e30.c"])
def test_unreadable_tokens(token):
    with pytest.raises(LoginError, match="unreadable token"):
        token_expiry(token)


def test_receiver_ignores_strangers_and_takes_one_login():
    with LoginReceiver() as receiver:
        assert post(receiver, login_response(), key="wrong")[0] == 403
        assert post(receiver, login_response(), key="")[0] == 403
        assert post(receiver, login_response(), host="evil.example")[0] == 403
        assert post(receiver, login_response(), path="/")[0] == 403
        assert post(receiver, b"")[0] == 413
        assert post(receiver, login_response(token="x")) == (400, "the login response has an unreadable token")
        with pytest.raises(LoginError, match="userscript"):
            receiver.wait(0.1)

        assert post(receiver, login_response()) == (200, "ok")
        assert receiver.wait(5)["memberid"] == "MEM1"
        assert post(receiver, login_response(memberid="OTHER"))[0] == 410
        assert receiver.wait(5)["memberid"] == "MEM1"


def test_receiver_only_listens_on_loopback_with_a_fresh_key():
    first, second = LoginReceiver(), LoginReceiver()
    try:
        assert first._server.server_address[0] == "127.0.0.1"
        assert first.key != second.key
        url = urlsplit(first.url)
        assert first.key in url.fragment and first.key not in url.path + url.query
    finally:
        first._server.server_close()
        second._server.server_close()


def fake_browser(url):
    """Does what the userscript does, from the URL alone."""
    args = parse_qs(urlsplit(url).fragment)
    port = int(args["port"][0])

    def sign_in():
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("POST", "/login", json.dumps(login_response()), {"X-Pyjiit-Key": args["key"][0]})
        conn.getresponse().read()

    threading.Thread(target=sign_in).start()
    return True


def test_google_login_replaces_the_session(monkeypatch):
    monkeypatch.setattr(wrapper, "browser_login", lambda timeout: browser_login(timeout, fake_browser))
    portal = Webportal()
    first = portal.google_login(timeout=5)
    assert portal.session is first
    assert first.to_dict()["username"] == "TEST NAME"
    assert portal.google_login(timeout=5) is portal.session is not first


def test_page_is_printed_if_no_browser_opens(capsys):
    with pytest.raises(LoginError):
        browser_login(0.1, open_browser=lambda url: False)
    assert login_module.LOGIN_PAGE in capsys.readouterr().out
