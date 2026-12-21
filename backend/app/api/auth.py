"""
Sign in with Google (OAuth 2.0 authorization-code flow).

  GET /google/login     the browser navigates here; we set a random `state`
                        cookie and redirect to Google's consent screen
  GET /google/callback  Google redirects back with ?code&state; we check the
                        state against the cookie, exchange the code, read the
                        user's Google profile, upsert a User and hand our own
                        JWT to the SPA at {FRONTEND_BASE_URL}/callback?token=

Failures redirect to {FRONTEND_BASE_URL}/?login_error=<reason> so the
landing page can say what went wrong instead of showing raw JSON.
"""
import secrets
from datetime import datetime, timedelta
from typing import Optional
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from jose import jwt
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.models.user import User

router = APIRouter()

GOOGLE_AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"

STATE_COOKIE = "cs_oauth_state"
STATE_COOKIE_PATH = "/api/auth/google"
STATE_MAX_AGE_SECONDS = 600


class LoginError(Exception):
    def __init__(self, reason: str):
        self.reason = reason


@router.get("/google/login")
def google_login():
    if not settings.google_client_id or not settings.google_client_secret:
        return _login_failed("not_configured")

    state = secrets.token_urlsafe(32)
    params = urlencode(
        {
            "client_id": settings.google_client_id,
            "redirect_uri": settings.google_redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "prompt": "select_account",
        }
    )
    response = RedirectResponse(url=f"{GOOGLE_AUTHORIZE_URL}?{params}")
    # The state cookie ties the callback to the browser that started the
    # login (CSRF protection). SameSite=Lax still sends it on Google's
    # top-level redirect back to us.
    response.set_cookie(
        STATE_COOKIE,
        state,
        max_age=STATE_MAX_AGE_SECONDS,
        path=STATE_COOKIE_PATH,
        httponly=True,
        samesite="lax",
        secure=settings.google_redirect_uri.startswith("https://"),
    )
    return response


@router.get("/google/callback")
async def google_callback(
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
    db: Session = Depends(get_db),
):
    try:
        if error:
            raise LoginError("cancelled" if error == "access_denied" else "google_error")
        expected_state = request.cookies.get(STATE_COOKIE)
        if not code or not state or not expected_state or not secrets.compare_digest(state, expected_state):
            raise LoginError("invalid_state")

        profile = await _fetch_google_profile(code)
        user = _upsert_google_user(db, profile)
    except LoginError as e:
        return _login_failed(e.reason)

    response = RedirectResponse(
        url=f"{settings.frontend_base_url}/callback?token={_create_jwt(str(user.id))}"
    )
    response.delete_cookie(STATE_COOKIE, path=STATE_COOKIE_PATH)
    return response


async def _fetch_google_profile(code: str) -> dict:
    """Exchanges the authorization code and returns Google's userinfo claims."""
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            token_resp = await client.post(
                GOOGLE_TOKEN_URL,
                data={
                    "code": code,
                    "client_id": settings.google_client_id,
                    "client_secret": settings.google_client_secret,
                    "redirect_uri": settings.google_redirect_uri,
                    "grant_type": "authorization_code",
                },
            )
            access_token = token_resp.json().get("access_token") if token_resp.is_success else None
            if not access_token:
                raise LoginError("google_error")

            info_resp = await client.get(
                GOOGLE_USERINFO_URL,
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if not info_resp.is_success:
                raise LoginError("google_error")
            return info_resp.json()
    except httpx.HTTPError:
        raise LoginError("google_error")


def _upsert_google_user(db: Session, profile: dict) -> User:
    """
    Finds the user by Google id; failing that, links an existing account
    with the same verified email (e.g. one created under the old GitHub
    sign-in); failing that, creates a new user.
    """
    google_id = profile.get("sub")
    email = (profile.get("email") or "").strip().lower() or None
    if not google_id or not email or not profile.get("email_verified"):
        raise LoginError("unverified_email")

    user = db.query(User).filter(User.google_id == google_id).first()
    if user is None:
        user = db.query(User).filter(func.lower(User.email) == email).first()
        if user is not None and user.google_id:
            # Email belongs to a different Google account (e.g. the address
            # was reassigned). Don't hand that account over.
            raise LoginError("email_in_use")

    if user is None:
        user = User(
            google_id=google_id,
            email=email,
            name=profile.get("name"),
            avatar_url=profile.get("picture"),
        )
        db.add(user)
    else:
        user.google_id = google_id
        if not user.avatar_url and profile.get("picture"):
            user.avatar_url = profile["picture"]

    db.commit()
    db.refresh(user)
    return user


def _login_failed(reason: str) -> RedirectResponse:
    response = RedirectResponse(url=f"{settings.frontend_base_url}/?{urlencode({'login_error': reason})}")
    response.delete_cookie(STATE_COOKIE, path=STATE_COOKIE_PATH)
    return response


def _create_jwt(user_id: str) -> str:
    expire = datetime.utcnow() + timedelta(minutes=settings.jwt_expire_minutes)
    payload = {"sub": user_id, "exp": expire}
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)
