import base64
import json
from datetime import datetime

import pytest

import pyjiit.wrapper as wrapper
from pyjiit.utils import IST
from pyjiit.wrapper import Webportal, WebportalSession

LOGIN_TIME = datetime(2026, 12, 31, 10, 30, 0, tzinfo=IST)


def login_response():
    claims = base64.b64encode(json.dumps({"exp": 1800000000}).encode()).decode()
    return {
        "regdata": {
            "institutelist": [{"label": "JIIT", "value": "INST"}],
            "memberid": "MEM",
            "userid": "USER",
            "token": f"header.{claims}.signature",
            "clientid": "JAYPEE",
            "membertype": "S",
            "name": "TEST STUDENT",
            "Username": "TEST",
            "enrollmentno": "123",
        }
    }


def test_session_survives_json():
    saved = WebportalSession(login_response(), LOGIN_TIME).to_dict()
    restored = WebportalSession.from_dict(json.loads(json.dumps(saved)))

    assert restored.to_dict() == saved
    assert restored.token == login_response()["regdata"]["token"]
    assert restored.instituteid == "INST"
    assert restored.expiry == datetime.fromtimestamp(1800000000)


def test_token_date_is_kept_verbatim():
    saved = WebportalSession(login_response(), LOGIN_TIME).to_dict()
    assert saved["tokenDate"] == "Thu Dec 31 2026 10:30:00 GMT+0530 (India Standard Time)"

    saved["tokenDate"] = "exactly what was saved"
    assert WebportalSession.from_dict(saved).to_dict()["tokenDate"] == "exactly what was saved"


@pytest.mark.parametrize("subject", ["a", "ab", "abc", "~~~???"])
def test_unpadded_tokens_can_be_restored(subject):
    claims = json.dumps({"sub": subject, "exp": 1800000000}, separators=(",", ":")).encode()
    payload = base64.urlsafe_b64encode(claims).rstrip(b"=").decode()
    saved = WebportalSession(login_response(), LOGIN_TIME).to_dict()
    saved["token"] = f"header.{payload}.signature"

    restored = WebportalSession.from_dict(saved)
    assert restored.token == saved["token"]
    assert restored.expiry == datetime.fromtimestamp(1800000000)


def test_restored_webportal_makes_authenticated_calls(monkeypatch):
    calls = []

    class Response:
        status_code = 200
        headers = {}
        content = b'{"status": {"responseStatus": "Success"}, "response": {"bank": "ok"}}'

        def json(self):
            return json.loads(self.content)

    def request(self, method, url, **kwargs):
        calls.append(kwargs)
        return Response()

    monkeypatch.setattr(wrapper.requests.Session, "request", request)
    saved = WebportalSession(login_response(), LOGIN_TIME).to_dict()
    portal = Webportal(session=WebportalSession.from_dict(saved))

    assert portal.get_student_bank_info() == {"bank": "ok"}
    assert calls[0]["headers"]["Authorization"] == f"Bearer {saved['token']}"
    assert calls[0]["json"] == {"instituteid": "INST", "studentid": "MEM"}
