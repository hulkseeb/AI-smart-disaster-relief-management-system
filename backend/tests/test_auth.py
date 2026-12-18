import pytest
from fastapi import HTTPException

from app.auth import check_new_password, verify, hash_password


def test_password_hash_can_be_verified():
    hashed = hash_password("ReliefPass123")
    assert verify("ReliefPass123", hashed)
    assert not verify("WrongPassword", hashed)


def test_password_must_have_at_least_eight_characters():
    with pytest.raises(HTTPException) as exc:
        check_new_password("short")
    assert exc.value.status_code == 422


def test_password_cannot_exceed_bcrypt_limit():
    with pytest.raises(HTTPException) as exc:
        check_new_password("x" * 73)
    assert exc.value.status_code == 422


def test_eight_character_password_is_accepted():
    check_new_password("12345678")
