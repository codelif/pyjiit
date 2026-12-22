from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from pyjiit.utils import generate_date_seq

IST = timezone(timedelta(hours=5, minutes=30), "IST")


class PortalClock:
    """
    The portal's view of the current time.

    The portal's clock runs several minutes slow, and the AES key, the
    ``LocalName`` header and token expiry all follow it. Around midnight IST a
    client using its own clock sends a key for the wrong day and gets an empty
    answer. Every response's ``Date`` header updates :attr:`skew`, so the date
    sequence can be built from the portal's time instead of ours.

    :param system: Returns the machine's current time as an aware datetime.
        Defaults to the real clock; tests pass a fake one.
    """

    def __init__(self, system=None) -> None:
        self._system = system or (lambda: datetime.now(timezone.utc))
        #: How far the portal's clock is from ours (negative = portal is slow).
        self.skew = timedelta(0)

    def now(self) -> datetime:
        """:returns: The portal's current time (aware, UTC)"""
        return self._system() + self.skew

    def now_ist(self) -> datetime:
        """:returns: The portal's current time in IST, which the date sequence uses"""
        return self.now().astimezone(IST)

    def date_seq(self) -> str:
        """:returns: The date sequence the portal currently expects"""
        return generate_date_seq(self.now_ist())

    def observe(self, date_header) -> None:
        """
        Updates :attr:`skew` from an HTTP ``Date`` header. Missing or malformed
        headers are ignored.

        :param date_header: Value of the ``Date`` response header, e.g.
            ``"Mon, 21 Dec 2026 08:07:11 GMT"``
        """
        if not date_header:
            return
        try:
            server = parsedate_to_datetime(date_header)
        except (TypeError, ValueError, IndexError):
            return
        if server is None or server.tzinfo is None:
            return
        self.skew = server - self._system()
