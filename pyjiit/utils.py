import base64
import datetime
import json
import random
import string

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30), "IST")


def _now_ist():
    return datetime.datetime.now(IST)


def generate_date_seq(date=None):
    if date is None:
        date = _now_ist()
    i = str(date.day).zfill(2)
    a = str(date.month).zfill(2)
    r = str(date.year)[2:]
    t = str((date.weekday()+1) % 7)
    
    return i[0] + a[0] + r[0] + t + i[1] + a[1] + r[1]


def get_random_char_seq(n: int) -> str:
    charset = string.digits + string.ascii_letters

    return ''.join(random.choices(charset, k=n))


def decode_jwt_payload(token: str) -> dict:
    """Decode a JWT payload using URL-safe base64, restoring missing padding."""
    parts = token.split(".")
    if len(parts) < 2:
        raise ValueError("malformed JWT")
    payload = parts[1]
    if len(payload) % 4 == 1:
        raise ValueError("malformed JWT payload")
    payload += "=" * (-len(payload) % 4)
    decoded = base64.urlsafe_b64decode(payload)
    return json.loads(decoded)


