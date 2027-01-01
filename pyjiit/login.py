"""
Google sign-in through the user's own browser.

Google only hands out sign-ins for the portal to pages on the portal's own origin, so
the sign-in happens in the browser: ``userscript/pyjiit-login.user.js`` signs in there
and sends the portal's login response back to a small receiver on this machine.
"""
import base64
import binascii
import hmac
import json
import secrets
import threading
import time
import webbrowser
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from pyjiit.exceptions import LoginError

# Not a real page: the portal answers it with a tiny 404, which the userscript replaces.
LOGIN_PAGE = "https://webportal.jiit.ac.in:6011/studentportal/pyjiit-login"
MAX_BODY = 1024 * 1024


def parse_login_response(response) -> dict:
    """
    :param response: What the portal's ``generate-token-google-signin`` answered, as a
        dictionary or JSON text, with or without the ``status`` envelope
    :returns: The login fields
    :raises LoginError: If it isn't a successful login response
    """
    if isinstance(response, (str, bytes)):
        try:
            response = json.loads(response)
        except ValueError as exc:
            raise LoginError("the login response is not valid JSON") from exc
    if not isinstance(response, dict):
        raise LoginError("the login response is not a JSON object")

    status = response.get("status")
    if isinstance(status, dict) and status.get("responseStatus") != "Success":
        raise LoginError(f"the portal refused the login: {status.get('errors')}")
    fields = response.get("response", response)
    if isinstance(fields, dict) and isinstance(fields.get("regdata"), dict):
        fields = fields["regdata"]
    if not isinstance(fields, dict):
        raise LoginError("the login response has no login fields")
    # "value" is the institute id, without which no endpoint works
    missing = [key for key in ("token", "value", "memberid") if not fields.get(key)]
    if missing:
        raise LoginError(f"the login response has no {', '.join(missing)}")
    return fields


def token_expiry(token: str) -> datetime:
    """:returns: When a session token expires, going by its ``exp`` claim"""
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)  # JWTs leave the padding out
        return datetime.fromtimestamp(json.loads(base64.urlsafe_b64decode(payload))["exp"])
    except (IndexError, KeyError, TypeError, ValueError, binascii.Error) as exc:
        raise LoginError("the login response has an unreadable token") from exc


class LoginReceiver:
    """
    Waits on 127.0.0.1 for the userscript to deliver one login response. Requests
    without the one-time key are refused and don't end the wait.
    """

    def __init__(self) -> None:
        self.key = secrets.token_urlsafe(32)
        self.fields = None
        self._done = threading.Event()
        self._lock = threading.Lock()
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        """The page to open. The fragment stays in the browser, the portal never sees it."""
        return f"{LOGIN_PAGE}#port={self.port}&key={self.key}"

    def _handler(receiver):
        class Handler(BaseHTTPRequestHandler):
            timeout = 10

            def do_POST(self):
                # a website that rebinds its own name to 127.0.0.1 still sends that name
                if self.headers.get("Host") != f"127.0.0.1:{receiver.port}":
                    return self.answer(403, "wrong host")
                given = self.headers.get("X-Pyjiit-Key", "").encode("utf-8", "replace")
                if self.path != "/login" or not hmac.compare_digest(given, receiver.key.encode()):
                    return self.answer(403, "wrong key")
                try:
                    length = int(self.headers.get("Content-Length", ""))
                except ValueError:
                    return self.answer(411, "no length")
                if not 0 < length <= MAX_BODY:
                    return self.answer(413, "bad length")
                return self.answer(*receiver._accept(self.rfile.read(length)))

            def answer(self, code, message):
                body = message.encode()
                self.send_response(code)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                self.close_connection = True
                if code == 200:
                    self.wfile.flush()
                    receiver._done.set()

            def log_message(self, *args):
                pass

        return Handler

    def _accept(self, body):
        with self._lock:
            if self.fields is not None:
                return 410, "already signed in"
            try:
                fields = parse_login_response(body)
                token_expiry(fields["token"])
            except LoginError as exc:
                return 400, str(exc)
            self.fields = fields
            return 200, "ok"

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._server.shutdown()
        self._server.server_close()

    def wait(self, timeout: float) -> dict:
        """
        :returns: The login fields
        :raises LoginError: If nothing valid arrives within ``timeout`` seconds
        """
        deadline = time.monotonic() + timeout
        while not self._done.wait(min(0.5, max(0.0, deadline - time.monotonic()))):
            if time.monotonic() >= deadline:  # short waits keep Ctrl+C working on Windows
                raise LoginError(
                    f"no sign-in arrived within {timeout:g} seconds; is the pyjiit userscript "
                    "installed and enabled in the browser that opened?"
                )
        return self.fields


def browser_login(timeout: float = 180, open_browser=webbrowser.open) -> dict:
    """
    Opens the sign-in page and waits for the userscript to send the login response.

    :param timeout: Seconds to wait for the sign-in
    :param open_browser: Called with the page's URL; returns False if it couldn't open it
    :returns: The login fields
    :raises LoginError: If the sign-in doesn't complete in time
    """
    with LoginReceiver() as receiver:
        if not open_browser(receiver.url):
            print(f"Open this page in your browser to sign in:\n{receiver.url}")
        return receiver.wait(timeout)
