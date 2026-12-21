from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException
from jose import jwt

from app.api.auth import _create_jwt
from app.core.config import settings
from app.core.deps import get_current_user


def test_create_jwt_contains_expected_claims():
    token = _create_jwt("user-123")
    payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])

    assert payload["sub"] == "user-123"
    assert "exp" in payload


def test_get_current_user_accepts_valid_token(make_user, fake_db):
    user = make_user()
    token = _create_jwt(str(user.id))
    fake_db.query.return_value.filter.return_value.first.return_value = user

    result = get_current_user(authorization=f"Bearer {token}", db=fake_db)

    assert result is user


def test_get_current_user_rejects_missing_bearer_prefix(fake_db):
    with pytest.raises(HTTPException) as exc_info:
        get_current_user(authorization="not-a-bearer-token", db=fake_db)

    assert exc_info.value.status_code == 401


def test_get_current_user_rejects_expired_token(fake_db):
    expired_payload = {"sub": "user-123", "exp": datetime.utcnow() - timedelta(minutes=1)}
    expired_token = jwt.encode(expired_payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)

    with pytest.raises(HTTPException) as exc_info:
        get_current_user(authorization=f"Bearer {expired_token}", db=fake_db)

    assert exc_info.value.status_code == 401


def test_get_current_user_rejects_bad_signature(fake_db):
    forged_token = jwt.encode({"sub": "user-123"}, "wrong-secret", algorithm=settings.jwt_algorithm)

    with pytest.raises(HTTPException) as exc_info:
        get_current_user(authorization=f"Bearer {forged_token}", db=fake_db)

    assert exc_info.value.status_code == 401


def test_get_current_user_rejects_token_for_deleted_user(fake_db):
    token = _create_jwt("00000000-0000-0000-0000-000000000000")
    fake_db.query.return_value.filter.return_value.first.return_value = None

    with pytest.raises(HTTPException) as exc_info:
        get_current_user(authorization=f"Bearer {token}", db=fake_db)

    assert exc_info.value.status_code == 401


# ---------- Google sign-in ----------

import asyncio
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlparse

from starlette.requests import Request

from app.api import auth
from app.api.auth import LoginError, STATE_COOKIE, _upsert_google_user, google_callback, google_login
from app.models.user import User


@pytest.fixture
def google_configured(monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", "client-id")
    monkeypatch.setattr(settings, "google_client_secret", "client-secret")
    monkeypatch.setattr(settings, "frontend_base_url", "http://app.test")


def _request_with_state(state):
    headers = [(b"cookie", f"{STATE_COOKIE}={state}".encode())] if state else []
    return Request({"type": "http", "headers": headers})


def _query(response):
    url = urlparse(response.headers["location"])
    return url, {k: v[0] for k, v in parse_qs(url.query).items()}


def test_google_login_redirects_to_google_with_state_cookie(google_configured):
    response = google_login()

    url, query = _query(response)
    assert url.netloc == "accounts.google.com"
    assert query["client_id"] == "client-id"
    assert query["scope"] == "openid email profile"
    cookie = response.headers["set-cookie"]
    assert f"{STATE_COOKIE}={query['state']}" in cookie
    assert "HttpOnly" in cookie


def test_google_login_without_credentials_reports_not_configured(monkeypatch):
    monkeypatch.setattr(settings, "google_client_id", "")
    monkeypatch.setattr(settings, "frontend_base_url", "http://app.test")

    _, query = _query(google_login())

    assert query["login_error"] == "not_configured"


@pytest.mark.parametrize(
    "cookie_state, params, reason",
    [
        ("abc", dict(code="c", state="different"), "invalid_state"),
        (None, dict(code="c", state="abc"), "invalid_state"),
        ("abc", dict(code=None, state="abc"), "invalid_state"),
        ("abc", dict(error="access_denied"), "cancelled"),
        ("abc", dict(error="server_error"), "google_error"),
    ],
)
def test_google_callback_rejects_bad_requests(google_configured, fake_db, cookie_state, params, reason):
    response = asyncio.run(google_callback(_request_with_state(cookie_state), db=fake_db, **params))

    url, query = _query(response)
    assert url.path == "/"
    assert query["login_error"] == reason
    fake_db.commit.assert_not_called()


def test_google_callback_issues_jwt_for_user(google_configured, fake_db, make_user, monkeypatch):
    user = make_user()
    fetch = AsyncMock(return_value={"sub": "g-1", "email": "a@b.c", "email_verified": True})
    monkeypatch.setattr(auth, "_fetch_google_profile", fetch)
    monkeypatch.setattr(auth, "_upsert_google_user", lambda db, profile: user)

    response = asyncio.run(google_callback(_request_with_state("abc"), code="the-code", state="abc", db=fake_db))

    url, query = _query(response)
    assert url.path == "/callback"
    payload = jwt.decode(query["token"], settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    assert payload["sub"] == str(user.id)
    fetch.assert_awaited_once_with("the-code")


def test_upsert_creates_new_google_user(fake_db):
    fake_db.query.return_value.filter.return_value.first.side_effect = [None, None]

    user = _upsert_google_user(
        fake_db,
        {"sub": "g-1", "email": "New@Example.com", "email_verified": True, "name": "New Person", "picture": "pic"},
    )

    assert isinstance(user, User)
    assert (user.google_id, user.email, user.name, user.avatar_url) == ("g-1", "new@example.com", "New Person", "pic")
    assert user.profile_completed_at is None
    fake_db.add.assert_called_once_with(user)
    fake_db.commit.assert_called_once()


def test_upsert_returns_existing_google_user(fake_db, make_user):
    existing = make_user(google_id="g-1")
    fake_db.query.return_value.filter.return_value.first.return_value = existing

    user = _upsert_google_user(fake_db, {"sub": "g-1", "email": "octocat@example.com", "email_verified": True})

    assert user is existing
    fake_db.add.assert_not_called()


def test_upsert_links_legacy_account_with_same_email(fake_db, make_user):
    legacy = make_user(google_id=None, github_id="12345", github_username="octocat", avatar_url="old")
    fake_db.query.return_value.filter.return_value.first.side_effect = [None, legacy]

    user = _upsert_google_user(
        fake_db, {"sub": "g-9", "email": "octocat@example.com", "email_verified": True, "picture": "new"}
    )

    assert user is legacy
    assert legacy.google_id == "g-9"
    assert legacy.avatar_url == "old"  # keep what they had
    fake_db.add.assert_not_called()


def test_upsert_refuses_email_owned_by_another_google_account(fake_db, make_user):
    other = make_user(google_id="g-other")
    fake_db.query.return_value.filter.return_value.first.side_effect = [None, other]

    with pytest.raises(LoginError) as exc_info:
        _upsert_google_user(fake_db, {"sub": "g-9", "email": "octocat@example.com", "email_verified": True})

    assert exc_info.value.reason == "email_in_use"
    fake_db.commit.assert_not_called()


@pytest.mark.parametrize(
    "profile",
    [
        {"sub": "g-1", "email": "a@b.c", "email_verified": False},
        {"sub": "g-1", "email_verified": True},
        {"email": "a@b.c", "email_verified": True},
    ],
)
def test_upsert_requires_verified_email_and_id(fake_db, profile):
    with pytest.raises(LoginError) as exc_info:
        _upsert_google_user(fake_db, profile)

    assert exc_info.value.reason == "unverified_email"
