import datetime

import pytest

from pyjiit import encryption, utils

PAYLOAD = {"instituteid": "TEST"}

# (IST date, date sequence, ciphertext of {"instituteid":"TEST"}), from ktjiit's CryptoTest.kt
VECTORS = [
    (datetime.date(2026, 9, 23), "2023396", "0OE33AqLdJLsiqun/b7P0ebzcZlU9Zex+WARnofRJmk="),
    (datetime.date(2026, 9, 20), "2020096", "6OcujOtkGhS78wcGcPqDz/SQLWnIHprl1x2aIuWVdq8="),
    # 2026-09-20 18:30 UTC is already 2026-09-21 00:00 in IST
    (datetime.date(2026, 9, 21), "2021196", "NFduuMZDQ4pnjC6rENqxPC3BIz9Ss0uI1lxVmttCoNg="),
    (datetime.date(2027, 1, 1), "0025117", "QaE6RaKmOSXveL+WS5Yjun1r6o39jDJ10IwjB69Hk2Q="),
]


@pytest.mark.parametrize("date, seq, cipher", VECTORS)
def test_generate_date_seq(date, seq, cipher):
    assert utils.generate_date_seq(date) == seq


@pytest.mark.parametrize("date, seq, cipher", VECTORS)
def test_generate_key(date, seq, cipher):
    assert encryption.generate_key(date) == f"qa8y{seq}ty1pn".encode()


@pytest.mark.parametrize("date, seq, cipher", VECTORS)
def test_serialize_payload(date, seq, cipher):
    assert encryption.serialize_payload(PAYLOAD, date=date) == cipher


@pytest.mark.parametrize("date, seq, cipher", VECTORS)
def test_deserialize_payload(date, seq, cipher):
    assert encryption.deserialize_payload(cipher, date=date) == PAYLOAD


@pytest.mark.parametrize("date, seq, cipher", VECTORS)
def test_round_trip(date, seq, cipher):
    token = encryption.serialize_payload({"a": 1, "b": "x"}, date=date)
    assert encryption.deserialize_payload(token, date=date) == {"a": 1, "b": "x"}


def test_different_dates_give_different_ciphertext():
    a = encryption.serialize_payload(PAYLOAD, date=VECTORS[0][0])
    b = encryption.serialize_payload(PAYLOAD, date=VECTORS[1][0])
    assert a != b