from datetime import datetime
from pprint import pformat
from pyjiit.encryption import serialize_payload, generate_local_name
from pyjiit.clock import IST, PortalClock
from pyjiit.exam import ExamEvent
from pyjiit.login import browser_login, parse_login_response, token_expiry
from pyjiit.registration import Registrations
from pyjiit.tokens import Captcha
from pyjiit.default import CAPTCHA
from pyjiit.utils import decode_jwt_payload, generate_date_seq
from pyjiit.exceptions import (
    APIError, LoginError, NotLoggedIn, SessionExpired, AccountAPIError,
    Forbidden, ServerUnavailable, ServerError, EmptyResponse, Malformed,
    NetworkError, Untrusted,
)
from pyjiit.attendance import AttendanceMeta, AttendanceHeader, Semester

from functools import wraps
import requests
import json
import base64
import time


API = "https://webportal.jiit.ac.in:6011/StudentPortalAPI"
# (connect, read) timeout in seconds, same shape as the portal's retry window
DEFAULT_TIMEOUT = (15, 45)
# delays before retrying a transient failure on a read
RETRY_DELAYS = (0.5, 1.5)


def _error_text(resp) -> str:
    """Best-effort error text from a portal error response."""
    data = None
    try:
        data = resp.json()
    except Exception:
        pass
    if isinstance(data, dict):
        status = data.get("status")
        if isinstance(status, dict):
            errors = _extract_errors(status)
            if errors:
                return "; ".join(errors)
        for key in ("error", "message", "detail"):
            value = data.get(key)
            if isinstance(value, str) and value:
                return value
    text = getattr(resp, "text", "") or ""
    return text.strip()[:300]


def _extract_errors(status: dict) -> list:
    """Read the status.errors list, which may hold strings or objects."""
    errors = status.get("errors")
    if errors is None:
        error = status.get("error")
        if isinstance(error, str) and error:
            return [error]
        return []
    if isinstance(errors, str):
        return [errors]
    if not isinstance(errors, list):
        return [str(errors)]
    result = []
    for item in errors:
        if isinstance(item, str):
            result.append(item)
        elif isinstance(item, dict):
            for key in ("message", "error", "detail", "description"):
                value = item.get(key)
                if isinstance(value, str) and value:
                    result.append(value)
                    break
            else:
                result.append(str(item))
        elif item is not None:
            result.append(str(item))
    return result

def authenticated(method):
    """
    :param method: A method of Webportal class
    :returns: A wrapper to method with checks for session invalidation
    """
    @wraps(method)
    def wrapper(self, *args, **kwargs):
        if self.session is None:
            raise NotLoggedIn

        # Commenting this because rn the webportal api is bugged,
        # and returns wrong expiry time for prefectly valid cookies
        # if self.session.expiry < datetime.now():
        #     raise SessionExpired

        return method(self, *args, **kwargs)
    wrapper.__doc__ = method.__doc__
    return wrapper

class WebportalSession:
    """
    Class which contains session cookies for JIIT Webportal
    """
    def __init__(self, resp: dict, now: datetime = None) -> None:
        self.raw_response = resp
        self.regdata: dict = resp['regdata']

        institute = self.regdata['institutelist'][0]
        self.institute: str = institute['label']
        self.instituteid: str = institute['value']
        self.memberid: str = self.regdata['memberid']

        self.userid: str = self.regdata['userid']

        self.token: str = self.regdata['token']
        expiry_timestamp = decode_jwt_payload(self.token)['exp']
        self.expiry = datetime.fromtimestamp(expiry_timestamp)

        self.clientid = self.regdata["clientid"]
        self.membertype = self.regdata["membertype"]
        self.name = self.regdata["name"]
        self.username = self.regdata.get("Username", "")
        self.enrollmentno = self.regdata.get("enrollmentno", "")

        now = now or datetime.now(IST)
        self.token_date = now.strftime("%a %b %d %Y %H:%M:%S GMT+0530 (India Standard Time)")
        self.obtained_at = int(now.timestamp() * 1000)

    def to_dict(self) -> dict:
        """
        :returns: A JSON-friendly dictionary to save. It holds the login token,
            so store it like a password
        """
        return {
            "token": self.token,
            "username": self.username,
            "instituteId": self.instituteid,
            "instituteName": self.institute,
            "clientId": self.clientid,
            "memberId": self.memberid,
            "userId": self.userid,
            "enrollmentNo": self.enrollmentno,
            "name": self.name,
            "memberType": self.membertype,
            "tokenDate": self.token_date,
            "obtainedAt": self.obtained_at,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "WebportalSession":
        """
        :param data: A dictionary made by to_dict
        :returns: The saved WebportalSession
        """
        session = cls({"regdata": {
            "token": data["token"],
            "Username": data["username"],
            "institutelist": [{"label": data["instituteName"], "value": data["instituteId"]}],
            "clientid": data["clientId"],
            "memberid": data["memberId"],
            "userid": data["userId"],
            "enrollmentno": data["enrollmentNo"],
            "name": data["name"],
            "membertype": data["memberType"],
        }})
        session.token_date = data["tokenDate"]
        session.obtained_at = data["obtainedAt"]
        return session

    @classmethod
    def from_login_response(cls, response, now: datetime = None) -> "WebportalSession":
        """
        :param response: The portal's answer to a Google sign-in, which has the institute's
            fields at the top level instead of in a list
        :param now: When the login happened, in the portal's time (defaults to now)
        :returns: WebportalSession object
        :raises LoginError: If it isn't a successful login response
        """
        fields = parse_login_response(response)
        token_expiry(fields["token"])  # a LoginError if it can't be read
        optional = {"userid": "", "clientid": "", "membertype": "", "name": ""}
        institute = {"label": fields.get("label", ""), "value": fields["value"]}
        return cls({"regdata": {**optional, **fields, "institutelist": [institute]}}, now)

    def get_headers(self, date=None):
        """
        :param date: Date to build the LocalName header for (defaults to today)
        :returns: A dictionary with Authorization HTTP headers
        """
        return {
            "Authorization": f"Bearer {self.token}",
            "LocalName": generate_local_name(date)
        }

class EncryptedPayload:
    """
    A payload to send encrypted. It is encrypted when the request is sent, with
    the key for the portal's current day, so a retry after a clock correction
    re-encrypts it with the right key.
    """
    def __init__(self, payload: dict) -> None:
        self.payload = payload

class Webportal:
    """
    Class which implements the functionality for
    JIIT Webportal

    :param clock: PortalClock tracking the portal's time (a new one by default)
    :param session: A saved WebportalSession, to skip logging in
    """

    def __init__(self, clock: PortalClock = None, session: WebportalSession = None,
                 timeout=DEFAULT_TIMEOUT, retry_delays=RETRY_DELAYS) -> None:
        self.session = session
        self.clock = clock or PortalClock()
        self.timeout = timeout
        self.retry_delays = tuple(retry_delays)
        self._http = requests.Session()

    def __str__(self) -> str:
        return "Driver Class for JIIT Webportal"

    def __send(self, method, url, authenticated, kwargs):
        """
        Sends one request keyed to the portal's current day, and learns the
        portal's clock from the response.

        :returns: (response, date sequence used for the request)
        """
        now = self.clock.now_ist()
        if authenticated:
            header = self.session.get_headers(now) # Assumes calling method is authenticated
        else:
            header = {"LocalName": generate_local_name(now)}

        request = dict(kwargs)
        request["headers"] = {**(kwargs.get("headers") or {}), **header}
        request.setdefault("timeout", self.timeout)
        for key in ("json", "data"):
            if isinstance(request.get(key), EncryptedPayload):
                request[key] = serialize_payload(request[key].payload, now)

        try:
            resp = self._http.request(method, url, **request)
        except requests.exceptions.SSLError as exc:
            raise Untrusted(str(exc)) from exc
        except requests.exceptions.Timeout as exc:
            error = NetworkError(str(exc))
            error.timeout = True
            raise error from exc
        except requests.exceptions.RequestException as exc:
            raise NetworkError(str(exc)) from exc
        self.clock.observe(resp.headers.get("Date"))
        return resp, generate_date_seq(now)

    def __send_retrying_on_skew(self, method, url, authenticated=False, **kwargs):
        """
        A fresh client doesn't know the portal's clock yet. Around midnight our
        date sequence and the portal's disagree, and the portal answers with an
        empty body. That answer still carries a Date header, so if the corrected
        date sequence differs from the one we used, retry once.
        """
        resp, used = self.__send(method, url, authenticated, kwargs)
        if not resp.content.strip() and self.clock.date_seq() != used:
            resp, used = self.__send(method, url, authenticated, kwargs)
        return resp

    def __http_errors(self, resp):
        """Map HTTP-level failures to explicit exceptions."""
        code = resp.status_code
        shape = f"{resp.headers.get('Content-Type', 'no type')}, {len(resp.content)} bytes"
        if code == 401:
            raise SessionExpired(_error_text(resp) or "session expired")
        if code == 403:
            raise Forbidden(_error_text(resp) or "forbidden")
        if code >= 500:
            data = None
            try:
                data = resp.json()
            except Exception:
                pass
            if isinstance(data, dict) and isinstance(data.get("status"), dict):
                # A real portal envelope: unwrap it like a 4xx so its errors survive.
                return
            if isinstance(data, dict):
                error = data.get("error") if isinstance(data.get("error"), str) else None
                detail = data.get("message") or data.get("detail")
                detail = detail if isinstance(detail, str) else None
                raise ServerError(code, shape, error, detail)
            raise ServerUnavailable(code, shape)

    def __unwrap(self, resp, exception):
        self.__http_errors(resp)
        code = resp.status_code
        if not resp.content.strip():
            if code >= 400:
                raise exception(f"HTTP {code} with empty response from the portal")
            raise EmptyResponse()
        try:
            data = resp.json()
        except ValueError as exc:
            raise Malformed(f"not an envelope (http {code})") from exc
        if not isinstance(data, dict):
            raise Malformed(f"not an envelope (http {code})")

        status = data.get("status")
        if type(status) is int and status == 401:
            raise SessionExpired(data.get("error", "session expired"))
        if code >= 400 and not isinstance(status, dict):
            raise Malformed(f"not an envelope (http {code})")
        if isinstance(status, dict):
            if status.get("responseStatus") != "Success" or code >= 400:
                errors = _extract_errors(status)
                message = "; ".join(errors) if errors else "status:\n" + pformat(status)
                raise exception(message)
        elif status is not None:
            raise Malformed(f"not an envelope (http {code})")
        return data

    def __hit(self, method, url, **kwargs):
        exception = kwargs.pop("exception", None) or APIError
        authenticated = kwargs.pop("authenticated", False)
        retry = kwargs.pop("retry", True)

        delays = self.retry_delays if retry else ()
        for attempt in range(len(delays) + 1):
            try:
                resp = self.__send_retrying_on_skew(method, url, authenticated, **kwargs)
                return self.__unwrap(resp, exception)
            except (ServerUnavailable, NetworkError, EmptyResponse) as exc:
                if (
                    isinstance(exc, Untrusted)
                    or getattr(exc, "timeout", False)
                    or attempt >= len(delays)
                ):
                    raise
                time.sleep(delays[attempt])


    def student_login(self, username: str, password: str, captcha: Captcha) -> WebportalSession:
        """
        :param username: A username
        :param password: A password
        :param captcha: Captcha object
        :returns: WebportalSession object (Also sets the internal session variable to this)
        :raises LoginError: Raised for any error in the remote API while Logging in
        """
        pretoken_endpoint = "/token/pretoken-check"
        token_endpoint = "/token/generatewebtoken"


        payload = {
            "username": username,
            "usertype": "S",
            "captcha": captcha.payload()
        }
        payload = EncryptedPayload(payload)

        resp = self.__hit("POST", API+pretoken_endpoint, data=payload, exception=LoginError, retry=False)

        payload = resp["response"]
        payload.pop("rejectedData")

        payload['Modulename'] = 'STUDENTMODULE'
        payload['passwordotpvalue'] = password
        payload = EncryptedPayload(payload)

        resp = self.__hit("POST", API+token_endpoint, data=payload, exception=LoginError, retry=False)

        self.session = WebportalSession(resp['response'], self.clock.now_ist())

        return self.session

    def google_login(self, timeout: float = 180) -> WebportalSession:
        """
        Signs in with Google in the browser, which needs the pyjiit userscript (see the
        usage docs). Call it again when the session expires: if the browser is still
        signed in to Google, that usually takes no clicks.

        :param timeout: Seconds to wait for the sign-in
        :returns: WebportalSession object (Also sets the internal session variable to this)
        :raises LoginError: If the sign-in doesn't complete in time
        """
        response = browser_login(timeout)
        self.session = WebportalSession.from_login_response(response, self.clock.now_ist())
        return self.session

    @classmethod
    def from_login_response(cls, response) -> "Webportal":
        """
        :param response: The portal's answer to generate-token-google-signin, as a dictionary
            or JSON text, e.g. copied from the browser's developer tools
        :returns: A logged in Webportal object
        :raises LoginError: If it isn't a successful login response
        """
        portal = cls()
        portal.session = WebportalSession.from_login_response(response)
        return portal

    def get_captcha(self) -> Captcha:
        """
        :returns: Captcha object with empty answer field
        :raises APIError: Raised for generic API error
        """
        ENDPOINT = "/token/getcaptcha"

        resp = self.__hit("GET", API+ENDPOINT)

        return Captcha.from_json(resp["response"])

    @authenticated
    def get_student_bank_info(self):
        """
        :returns: A dictionary with student bank info
        :raises APIError: Raised for generic API error
        """
        ENDPOINT = "/studentbankdetails/getstudentbankinfo"

        payload = {
                "instituteid": self.session.instituteid,
                "studentid": self.session.memberid
        }
        resp = self.__hit("POST", API+ENDPOINT, json=payload, authenticated=True)

        return resp["response"]

    @authenticated
    def get_student_personal_information(self):
        """
        :returns: A dictionary with student personal information
        :raises APIError: Raised for generic API error
        """
        ENDPOINT = "/studentpersinfo/getstudent-personalinformation"

        payload = {
            "instituteid": self.session.instituteid
        }
        resp = self.__hit("POST", API+ENDPOINT, json=payload, authenticated=True)

        return resp["response"]

    @authenticated
    def get_attendance_meta(self):
        """
        :returns: AttendanceMeta object
        :raises APIError: Raised for generic API error
        """
        ENDPOINT = "/StudentClassAttendance/getstudentInforegistrationforattendence"

        payload = {
            "clientid": self.session.clientid,
            "instituteid": self.session.instituteid,
            "membertype": self.session.membertype
        }

        resp = self.__hit("POST", API+ENDPOINT, json=payload, authenticated=True)

        return AttendanceMeta(resp["response"])

    @authenticated
    def get_attendance(self, header: AttendanceHeader, semester: Semester):
        """
        :param header: An AttendanceHeader object
        :param semester: A Semester object
        :returns: A dictionary with attendance data
        :raises APIError: Raised for generic API error
        """
        ENDPOINT = "/StudentClassAttendance/getstudentattendancedetail"

        payload = {
            "clientid": self.session.clientid,
            "instituteid": self.session.instituteid,
            "registrationcode": semester.registration_code,
            "registrationid": semester.registration_id,
            "stynumber": header.stynumber
        }
        payload = EncryptedPayload(payload)

        resp = self.__hit("POST", API+ENDPOINT, json=payload, authenticated=True)

        return resp["response"]

    @authenticated
    def set_password(self, old_pswd: str, new_pswd: str):
        """
        :param old_pswd: Old password string
        :param new_pswd: New password string
        :raises APIError: Raised for generic API error
        """
        ENDPOINT = "/clxuser/changepassword"

        payload = {
            "membertype": self.session.membertype,
            "oldpassword": old_pswd,
            "newpassword": new_pswd,
            "confirmpassword": new_pswd
        }

        resp = self.__hit("POST", API+ENDPOINT, json=payload, authenticated=True, exception=AccountAPIError, retry=False)


    @authenticated
    def get_registered_semesters(self):
        """
        :returns: A list of Semester objects
        :raises APIError: Raised for generic API error
        """
        ENDPOINT = "/reqsubfaculty/getregistrationList"

        payload = {
            "instituteid": self.session.instituteid,
            "studentid": self.session.memberid
        }
        payload = EncryptedPayload(payload)
        #meow

        resp = self.__hit("POST", API+ENDPOINT, json=payload, authenticated=True)

        return [Semester.from_json(i) for i in resp["response"]["registrations"]]

    @authenticated
    def get_registered_subjects_and_faculties(self, semester: Semester):
        """
        :param semester: A Semester object
        :returns: A Registrations object
        :raises APIError: Raised for generic API error
        """
        ENDPOINT = "/reqsubfaculty/getfaculties"

        payload = {
            "instituteid": self.session.instituteid,
            "studentid": self.session.memberid,
            "registrationid": semester.registration_id
        }
        payload = EncryptedPayload(payload)

        resp = self.__hit("POST", API+ENDPOINT, json=payload, authenticated=True)

        return Registrations(resp["response"])


    @authenticated
    def get_semesters_for_exam_events(self):
        """
        :returns: A list of Semester objects
        :raises APIError: Raised for generic API error
        """
        ENDPOINT = "/studentcommonsontroller/getsemestercode-withstudentexamevents"

        payload = {
            "clientid": self.session.clientid,
            "instituteid": self.session.instituteid,
            "memberid": self.session.memberid
        }
        payload = EncryptedPayload(payload)

        resp = self.__hit("POST", API+ENDPOINT, json=payload, authenticated=True)

        return [Semester.from_json(i) for i in resp["response"]["semesterCodeinfo"]["semestercode"]]

    @authenticated
    def get_exam_events(self, semester: Semester):
        """
        :param semester: A Semester object
        :returns: A list of ExamEvent objects
        :raises APIError: Raised for generic API error
        """
        ENDPOINT = "/studentcommonsontroller/getstudentexamevents"

        payload = {
            "instituteid": self.session.instituteid,
            "registationid": semester.registration_id # not a typo
        }
        payload = EncryptedPayload(payload)

        resp = self.__hit("POST", API+ENDPOINT, json=payload, authenticated=True)

        return [ExamEvent.from_json(i) for i in resp["response"]["eventcode"]["examevent"]]

    @authenticated
    def get_exam_schedule(self, exam_event: ExamEvent):
        """
        :param exam_event: An ExamEvent object
        :returns: A dictionary with exam schedule data
        :raises APIError: Raised for generic API error
        """
        ENDPOINT = "/studentsttattview/getstudent-examschedule"

        payload = {
            "instituteid": self.session.instituteid,
            "registrationid": exam_event.registration_id,
            "exameventid": exam_event.exam_event_id
        }
        payload = EncryptedPayload(payload)

        resp = self.__hit("POST", API+ENDPOINT, json=payload, authenticated=True)

        return resp["response"]

    @authenticated
    def get_semesters_for_marks(self):
        """
        :returns: A list of Semester objects
        :raises APIError: Raised for generic API error
        """
        ENDPOINT = "/studentcommonsontroller/getsemestercode-exammarks"

        payload = {
            "instituteid": self.session.instituteid,
            "memberid": self.session.memberid
        }
        payload = EncryptedPayload(payload)

        resp = self.__hit("POST", API+ENDPOINT, json=payload, authenticated=True)

        return [Semester.from_json(i) for i in resp["response"]["semestercode"]]
    
    @authenticated
    def download_marks(self, semester: Semester):
        """
        :returns: Raw bytes of the PDF file content
        :raises APIError: Raised for generic API error
        """
        ENDPOINT = (
            f"/studentsexamview/printstudent-exammarks/"
            f"{self.session.instituteid}/"
            f"{semester.registration_id}/"
            f"{semester.registration_code}"
        )
        url = API + ENDPOINT

        delays = self.retry_delays
        for attempt in range(len(delays) + 1):
            try:
                response = self.__send_retrying_on_skew("GET", url, authenticated=True)
                self.__http_errors(response)
                if response.status_code == 200:
                    if not response.content.strip():
                        raise EmptyResponse()
                    return response.content
                raise APIError(f"Failed to download marks PDF: {response.status_code} {response.text}")
            except (ServerUnavailable, NetworkError, EmptyResponse) as exc:
                if (
                    isinstance(exc, Untrusted)
                    or getattr(exc, "timeout", False)
                    or attempt >= len(delays)
                ):
                    raise
                time.sleep(delays[attempt])

    @authenticated
    def get_semesters_for_grade_card(self):
        """
        :returns: A list of Semester objects.
        :raises APIError: Raised for generic API error
        """
        ENDPOINT = "/studentgradecard/getregistrationList"
        payload = {
            "instituteid": self.session.instituteid,
                   }
        payload = EncryptedPayload(payload)
        
        resp = self.__hit("POST", API+ENDPOINT, json=payload, authenticated=True)

        return [Semester.from_json(i) for i in resp["response"]["registrations"]]
    

    @authenticated
    def __get_program_and_branch_id(self):
        """
        :returns: Dictionary containing Branch ID and Program ID for grade card.
        :raises APIError: Raised for generic API error
        """
        ENDPOINT = "/studentgradecard/getstudentinfo"
        payload = {
            "instituteid": self.session.instituteid
        }
        payload = EncryptedPayload(payload)
        resp = self.__hit("POST", API+ENDPOINT, json=payload, authenticated=True)
        program_id = resp["response"]["studentinfo"]["programid"]
        branch_id = resp["response"]["studentinfo"]["branchid"]        
        return {"programid" : program_id, "branchid": branch_id};

    @authenticated
    def get_grade_card(self, semester: Semester):
        """
        :params semester: A Semester object
        :returns: Student grade card
        :raises APIError: Raised for generic API error 
        """
        program_and_branch_id = self.__get_program_and_branch_id()
        program_id = program_and_branch_id["programid"]
        branch_id = program_and_branch_id["branchid"]
        ENDPOINT = "/studentgradecard/showstudentgradecard"
        payload = {
            "branchid": branch_id,
            "instituteid": self.session.instituteid,
            "programid": program_id,
            "registrationid": semester.registration_id
        }
        payload = EncryptedPayload(payload)
        resp = self.__hit("POST", API+ENDPOINT, json=payload, authenticated=True)
        return resp["response"]
    
    @authenticated
    def get_sgpa_cgpa(self, stynumber: int = 0):
        """
        :params stynumber: An integer containing the number of the semester
        :returns: Dictionary containing SGPA and CGPA
        :raises APIError: Raised for generic API error
        """
        ENDPOINT = "/studentsgpacgpa/getallsemesterdata"
        payload = {
            "instituteid": self.session.instituteid,
            "studentid": self.session.memberid,
            "stynumber": stynumber
        }
        payload = EncryptedPayload(payload)
        resp = self.__hit("POST", API+ENDPOINT, json=payload, authenticated=True)
        return resp["response"]
    
    @authenticated
    def get_fines_msc_charges(self):
        """
        fetches any pending miscellaneous charges/fines for the logged-in student.
        :returns: The raw 'response' dict from the API.
                  If there are no pending payments, the API returns
                  status: Failure with error "NO APPROVED REQUEST FOUND".
        :raises APIError: on any non-Success responseStatus.
        """
        ENDPOINT = "/collectionpendingpayments/getpendingpaymentsdata"
        payload_dict = {
            "instituteid": self.session.instituteid,
            "studentid": self.session.memberid,
        }
        enc_payload = EncryptedPayload(payload_dict)
        resp = self.__hit("POST", API + ENDPOINT, json=enc_payload, authenticated=True)
        return resp["response"]

    @authenticated
    def get_fee_summary(self):
        """
        fetches the fee summary for the logged-in student.
        :returns: The raw 'response' dict from the API.
        :raises APIError: on any non-Success responseStatus.
        """
        ENDPOINT = "/studentfeeledger/loadfeesummary"
        payload_dict = {
            "instituteid": self.session.instituteid,
        }
        resp = self.__hit("POST", API + ENDPOINT, json=payload_dict, authenticated=True)
        return resp["response"]

    @authenticated
    def get_subject_choices(self, semester: Semester):
        """
        :param semester: A Semester object
        :returns: A dictionary with subject choices data
        :raises APIError: Raised for generic API error
        """
        # get the subject choice print - if the subject is allocated then resp["response"]["subjectpreferencegrid"] is an array of dict which would have an attribute subjectrunning == "Y"
        ENDPOINT = "/studentchoiceprint/getsubjectpreference"
        payload_dict = {
            "instituteid": self.session.instituteid,
            "clientid": self.session.clientid,
            "registrationid": semester.registration_id,
        }
        payload = EncryptedPayload(payload_dict)
        resp = self.__hit("POST", API + ENDPOINT, json=payload, authenticated=True)
        return resp["response"]

    @authenticated
    def get_subject_daily_attendance(self, semester: Semester, subject_id: str,
                                     subject_code: str, component_ids: list[str]):
        """
        :param semester: A Semester object
        :param subject_id: The ``subjectid`` of a row from :meth:`get_attendance`
        :param subject_code: The row's ``individualsubjectcode``, not its ``subjectcode``
            (which is ``NAME(CODE)``)
        :param component_ids: The row's non-empty ``Lsubjectcomponentid``,
            ``Tsubjectcomponentid`` and ``Psubjectcomponentid`` values, or a subset of them
        :returns: A dictionary with class by class attendance
        :raises APIError: Raised for generic API error, or if the portal has no data
        """
        ENDPOINT = "/StudentClassAttendance/getstudentsubjectpersentage" # not a typo

        payload = {
            "instituteid": self.session.instituteid,
            "subjectid": subject_id,
            "registrationid": semester.registration_id,
            "cmpidkey": [{"subjectcomponentid": c} for c in component_ids],
            "subjectcode": subject_code,
            "registrationcode": semester.registration_code
        }
        resp = self.__hit("POST", API+ENDPOINT, json=payload, authenticated=True)

        return resp["response"]

    @authenticated
    def get_credits(self):
        """
        :returns: A dictionary with registered, earned and required credits
        :raises APIError: Raised for generic API error
        """
        ENDPOINT = "/feedbackformcontroller/getCreadits" # not a typo

        payload = {
            "enrollmentNo": self.session.enrollmentno
        }
        resp = self.__hit("POST", API+ENDPOINT, json=payload, authenticated=True)

        return resp["response"]

    @authenticated
    def get_hostel_allocation(self):
        """
        :returns: A dictionary with hostel allocation details
        :raises APIError: Raised for generic API error, or if the portal has no data
        """
        ENDPOINT = "/myhostelallocationdetail/gethostelallocationdetail"

        payload = {
            "instituteid": self.session.instituteid
        }
        resp = self.__hit("POST", API+ENDPOINT, json=payload, authenticated=True)

        return resp["response"]

    @authenticated
    def get_semesters_for_subject_choices(self):
        """
        :returns: A list of Semester objects for :meth:`get_subject_choices`
        :raises APIError: Raised for generic API error, or if the portal has no data
        """
        ENDPOINT = "/studentchoiceprint/getsemestercodelist"

        resp = self.__hit("POST", API+ENDPOINT, json={}, authenticated=True)

        return [Semester.from_json(i) for i in resp["response"]["registrationcodelist"]]

    @authenticated
    def get_semesters_for_mooc(self):
        """
        :returns: A list of Semester objects for :meth:`get_mooc_status`
        :raises APIError: Raised for generic API error, or if the portal has no data
        """
        ENDPOINT = "/moocsubjectstatus/getsemestercodelist"

        payload = {
            "instituteid": self.session.instituteid
        }
        resp = self.__hit("POST", API+ENDPOINT, json=payload, authenticated=True)

        return [Semester.from_json(i) for i in resp["response"]]

    @authenticated
    def get_mooc_status(self, semester: Semester):
        """
        :param semester: A Semester object
        :returns: A dictionary with the status of MOOC requests
        :raises APIError: Raised for generic API error, or if the portal has no data
        """
        ENDPOINT = "/moocsubjectstatus/getsubjectstatus"

        payload = {
            "instituteid": self.session.instituteid,
            "registrationid": semester.registration_id
        }
        resp = self.__hit("POST", API+ENDPOINT, json=payload, authenticated=True)

        return resp["response"]

    @authenticated
    def get_marks_json(self, semester: Semester):
        """
        :param semester: A Semester object
        :returns: The portal's marks data, with only one record per subject. For event
            wise marks use :meth:`download_marks`
        :raises APIError: Raised for generic API error
        """
        ENDPOINT = "/studentsexamview/getstudent-exammarks"

        payload = {
            "instituteid": self.session.instituteid,
            "registrationid": semester.registration_id
        }
        resp = self.__hit("POST", API+ENDPOINT, json=payload, authenticated=True)

        return resp["response"]
