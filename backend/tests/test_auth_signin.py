from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.app.services import auth_service


class ProviderError(Exception):
    def __init__(self, message: str, status: int, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
        self.code = code


def _mock_auth_client(error: Exception) -> SimpleNamespace:
    def fail_sign_in(_: dict[str, str]) -> None:
        raise error

    return SimpleNamespace(
        auth=SimpleNamespace(sign_in_with_password=fail_sign_in),
    )


def test_sign_in_explains_unconfirmed_email(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        auth_service,
        "get_auth_client",
        lambda: _mock_auth_client(ProviderError("Email not confirmed", 400, "email_not_confirmed")),
    )

    with pytest.raises(HTTPException) as error:
        auth_service.sign_in("person@example.com", "a-long-enough-password")

    assert error.value.status_code == 401
    assert "verify your email" in error.value.detail


def test_sign_in_keeps_invalid_credentials_message(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        auth_service,
        "get_auth_client",
        lambda: _mock_auth_client(ProviderError("Invalid login credentials", 400, "invalid_credentials")),
    )

    with pytest.raises(HTTPException) as error:
        auth_service.sign_in("person@example.com", "a-long-enough-password")

    assert error.value.status_code == 401
    assert error.value.detail == "Email or password is incorrect"


def test_sign_in_does_not_mislabel_provider_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        auth_service,
        "get_auth_client",
        lambda: _mock_auth_client(ProviderError("Auth service unavailable", 500, "server_error")),
    )

    with pytest.raises(HTTPException) as error:
        auth_service.sign_in("person@example.com", "a-long-enough-password")

    assert error.value.status_code == 503
    assert "temporarily unavailable" in error.value.detail
