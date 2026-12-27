"""Default date sequence must follow IST (UTC+05:30), not the machine's local date."""

import base64
import datetime as dt

import pytest

from pyjiit import utils
from pyjiit.encryption import decrypt, generate_key, generate_local_name, serialize_payload

UTC = dt.timezone.utc

# 18:30 UTC is 00:00 IST, so each pair straddles the IST day change.
VECTORS = [
    (dt.datetime(2026, 12, 20, 18, 29, 59, tzinfo=UTC), "2120026"),
    (dt.datetime(2026, 12, 20, 18, 30, 0, tzinfo=UTC), "2121126"),
    (dt.datetime(2027, 1, 1, 18, 29, 59, tzinfo=UTC), "0025117"),
    (dt.datetime(2027, 1, 1, 18, 30, 0, tzinfo=UTC), "0026217"),
]


@pytest.mark.parametrize("utc_instant, expected", VECTORS)
def test_default_date_seq_uses_ist(monkeypatch, utc_instant, expected):
    monkeypatch.setattr(utils, "_now_ist", lambda: utc_instant.astimezone(utils.IST))
    assert utils.generate_date_seq() == expected


@pytest.mark.parametrize("utc_instant, expected", VECTORS)
def test_default_encryption_uses_ist(monkeypatch, utc_instant, expected):
    ist_date = utc_instant.astimezone(utils.IST)
    monkeypatch.setattr(utils, "_now_ist", lambda: ist_date)

    assert generate_key() == generate_key(ist_date)
    assert expected in decrypt(base64.b64decode(generate_local_name()), ist_date).decode()
    assert serialize_payload({"instituteid": "TEST"}) == serialize_payload(
        {"instituteid": "TEST"}, date=ist_date
    )
