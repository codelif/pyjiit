import base64
import json

import pytest

from pyjiit.utils import decode_jwt_payload


def _seg(obj):
    return base64.urlsafe_b64encode(json.dumps(obj, separators=(",", ":")).encode()).rstrip(b"=").decode()


@pytest.mark.parametrize(
    "exp,segment",
    [
        (1, _seg({"exp": 1})),          # len 12, remainder 0
        (12, _seg({"exp": 12})),        # len 14, remainder 2
        (123, _seg({"exp": 123})),      # len 15, remainder 3
    ],
)
def test_decode_jwt_payload_valid_remainders(exp, segment):
    assert len(segment) % 4 in (0, 2, 3)
    payload = decode_jwt_payload(f"header.{segment}.signature")
    assert payload["exp"] == exp


def test_decode_jwt_payload_urlsafe_chars():
    # payload containing urlsafe chars (- and _) once decoded from JSON bytes
    segment = _seg({"exp": 1800000000, "name": "a?~>"})
    payload = decode_jwt_payload(f"h.{segment}.s")
    assert payload["exp"] == 1800000000


def test_decode_jwt_payload_remainder_1_is_invalid():
    with pytest.raises(ValueError, match="malformed JWT payload"):
        decode_jwt_payload("header.A.signature")
