"""Read-only endpoints ported from ktjiit, checked against its sanitized responses."""

import base64
import json
from pathlib import Path

import pytest

import pyjiit.wrapper as wrapper
from pyjiit.attendance import Semester
from pyjiit.exceptions import NotLoggedIn
from pyjiit.wrapper import API, Webportal, WebportalSession

FIXTURES = Path(__file__).parent / "fixtures" / "responses"
SEMESTER = Semester(registration_code="2026ODDSEM", registration_id="REG2026ODD00001")
CLAIMS = base64.urlsafe_b64encode(b'{"exp": 1800000000}').decode()
TOKEN = f"header.{CLAIMS}.signature"


class FakeResponse:
    status_code = 200
    headers = {}

    def __init__(self, body: dict) -> None:
        self.content = json.dumps(body).encode()

    def json(self):
        return json.loads(self.content)


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def logged_in_session() -> WebportalSession:
    return WebportalSession({"regdata": {
        "institutelist": [{"label": "JIIT", "value": "INST"}],
        "memberid": "MEM",
        "userid": "USER",
        "token": TOKEN,
        "clientid": "JAYPEE",
        "membertype": "S",
        "name": "TEST STUDENT",
        "enrollmentno": "123",
    }})


def make_portal(monkeypatch, body: dict):
    calls = []

    def request(self, method, url, **kwargs):
        calls.append((method, url, kwargs))
        return FakeResponse(body)

    monkeypatch.setattr(wrapper.requests.Session, "request", request)
    return Webportal(session=logged_in_session()), calls


def assert_plain_post(calls: list, path: str, payload: dict) -> None:
    [(method, url, kwargs)] = calls
    assert method == "POST"
    assert url == API + path
    assert kwargs["headers"]["Authorization"] == f"Bearer {TOKEN}"
    assert kwargs["json"] == payload
    assert "data" not in kwargs


@pytest.mark.parametrize("fixture, subject_code, component_ids, cmpidkey", [
    ("daily_20B13HS311.json", "20B13HS311", ["CMP-L"],
     [{"subjectcomponentid": "CMP-L"}]),
    ("daily_26B16CS315.json", "26B16CS315", ["CMP-L", "CMP-P"],
     [{"subjectcomponentid": "CMP-L"}, {"subjectcomponentid": "CMP-P"}]),
])
def test_subject_daily_attendance(monkeypatch, fixture, subject_code, component_ids, cmpidkey):
    body = load(fixture)
    portal, calls = make_portal(monkeypatch, body)

    result = portal.get_subject_daily_attendance(SEMESTER, "SUB", subject_code, component_ids)

    assert result == body["response"]
    assert_plain_post(calls, "/StudentClassAttendance/getstudentsubjectpersentage", {
        "instituteid": "INST",
        "subjectid": "SUB",
        "registrationid": "REG2026ODD00001",
        "cmpidkey": cmpidkey,
        "subjectcode": subject_code,
        "registrationcode": "2026ODDSEM",
    })


def test_credits(monkeypatch):
    body = load("credits.json")
    portal, calls = make_portal(monkeypatch, body)

    assert portal.get_credits() == body["response"]
    assert_plain_post(calls, "/feedbackformcontroller/getCreadits", {"enrollmentNo": "123"})


def test_hostel_allocation(monkeypatch):
    body = load("hostel.json")
    portal, calls = make_portal(monkeypatch, body)

    assert portal.get_hostel_allocation() == body["response"]
    assert_plain_post(
        calls, "/myhostelallocationdetail/gethostelallocationdetail", {"instituteid": "INST"}
    )


def test_semesters_for_subject_choices(monkeypatch):
    portal, calls = make_portal(monkeypatch, load("choice_sems.json"))

    assert portal.get_semesters_for_subject_choices() == [
        Semester(registration_code="2026ODDSEM", registration_id="REG2026ODD00001"),
        Semester(registration_code="2026EVESEM", registration_id="REG2026EVE00001"),
    ]
    assert_plain_post(calls, "/studentchoiceprint/getsemestercodelist", {})


def test_semesters_for_mooc(monkeypatch):
    portal, calls = make_portal(monkeypatch, load("mooc_sems.json"))

    assert portal.get_semesters_for_mooc() == [
        Semester(registration_code="2026ODDSEM", registration_id="REG2026ODD00001"),
    ]
    assert_plain_post(calls, "/moocsubjectstatus/getsemestercodelist", {"instituteid": "INST"})


def test_mooc_status(monkeypatch):
    body = load("mooc_status.json")
    portal, calls = make_portal(monkeypatch, body)

    assert portal.get_mooc_status(SEMESTER) == body["response"]
    assert_plain_post(calls, "/moocsubjectstatus/getsubjectstatus", {
        "instituteid": "INST",
        "registrationid": "REG2026ODD00001",
    })


@pytest.mark.parametrize("method, args", [
    ("get_subject_daily_attendance", (SEMESTER, "SUB", "CODE", ["CMP"])),
    ("get_credits", ()),
    ("get_hostel_allocation", ()),
    ("get_semesters_for_subject_choices", ()),
    ("get_semesters_for_mooc", ()),
    ("get_mooc_status", (SEMESTER,)),
])
def test_requires_login(method, args):
    with pytest.raises(NotLoggedIn):
        getattr(Webportal(), method)(*args)


MARKS_JSON = {
    "status": {"responseStatus": "Success", "errors": None, "identifier": None},
    "response": {"ok": True},
}


def test_marks_json(monkeypatch):
    portal, calls = make_portal(monkeypatch, MARKS_JSON)

    assert portal.get_marks_json(SEMESTER) == MARKS_JSON["response"]
    assert_plain_post(calls, "/studentsexamview/getstudent-exammarks", {
        "instituteid": "INST",
        "registrationid": "REG2026ODD00001",
    })


def test_marks_json_requires_login():
    with pytest.raises(NotLoggedIn):
        Webportal().get_marks_json(SEMESTER)