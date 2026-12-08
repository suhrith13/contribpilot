import secrets
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

import httpx
import jwt
from cryptography.fernet import Fernet
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app import db
from app.settings import get_settings
from app.stores import get_redis

GITHUB_AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN_URL = "https://github.com/login/oauth/access_token"
OAUTH_SCOPES = "public_repo read:user"
bearer = HTTPBearer(auto_error=False)


class ReauthRequired(Exception):
    """Raised when the owner's GitHub token is missing or was revoked."""


def fernet() -> Fernet:
    """Encryption helper for storing the GitHub token at rest."""
    return Fernet(get_settings().token_encryption_key.encode())


def login_url() -> str:
    """Build the GitHub sign-in URL with a one-time state value against CSRF."""
    settings = get_settings()
    state = secrets.token_urlsafe(24)
    get_redis().set(f"oauth_state:{state}", "1", ex=600)
    query = {
        "client_id": settings.github_client_id,
        "redirect_uri": f"{settings.public_api_url}/auth/callback",
        "scope": OAUTH_SCOPES,
        "state": state,
    }
    return f"{GITHUB_AUTHORIZE_URL}?{urlencode(query)}"


def exchange_code(code: str, state: str, http: httpx.Client | None = None) -> str:
    """Check the state, then trade GitHub's one-time code for an access token."""
    if not get_redis().getdel(f"oauth_state:{state}"):
        raise HTTPException(400, "Invalid or expired sign-in state")
    settings = get_settings()
    client = http or httpx.Client(timeout=20)
    response = client.post(
        GITHUB_TOKEN_URL,
        headers={"Accept": "application/json"},
        data={"client_id": settings.github_client_id, "client_secret": settings.github_client_secret, "code": code},
    )
    token = response.json().get("access_token")
    if not token:
        raise HTTPException(400, "GitHub did not return an access token")
    return token


def save_user(login: str, token: str) -> str:
    """Store the user; only the owner's token is kept, and it is encrypted."""
    role = "owner" if login.lower() == get_settings().github_owner_login.lower() else "viewer"
    encrypted = fernet().encrypt(token.encode()).decode() if role == "owner" else None
    db.execute(
        """INSERT INTO users (github_login, role, access_token_encrypted) VALUES (%s, %s, %s)
           ON CONFLICT (github_login) DO UPDATE SET role = EXCLUDED.role,
           access_token_encrypted = COALESCE(EXCLUDED.access_token_encrypted, users.access_token_encrypted)""",
        (login, role, encrypted),
    )
    return role


def owner_token() -> str:
    """Return the owner's decrypted GitHub token for agent work."""
    row = db.fetch_one(
        "SELECT access_token_encrypted FROM users WHERE role = 'owner' AND access_token_encrypted IS NOT NULL"
    )
    if not row:
        raise ReauthRequired("The owner must sign in with GitHub first")
    return fernet().decrypt(row["access_token_encrypted"].encode()).decode()


def forget_owner_token() -> None:
    """Drop a token GitHub rejected, so the UI asks the owner to sign in again."""
    db.execute("UPDATE users SET access_token_encrypted = NULL WHERE role = 'owner'")


def jwt_key() -> str:
    """The signing key; refuse to run with a missing or weak one, since anyone could forge tokens."""
    secret = get_settings().jwt_secret
    if len(secret) < 32:
        raise RuntimeError("JWT_SECRET must be at least 32 characters")
    return secret


def create_jwt(login: str, role: str) -> str:
    """Issue a short-lived session token for our own API."""
    expires = datetime.now(UTC) + timedelta(minutes=get_settings().jwt_minutes)
    return jwt.encode({"sub": login, "role": role, "exp": expires}, jwt_key(), algorithm="HS256")


def decode_jwt(token: str) -> dict:
    """Verify signature and expiry, then return the claims."""
    try:
        return jwt.decode(token, jwt_key(), algorithms=["HS256"])
    except jwt.PyJWTError as error:
        raise HTTPException(401, "Invalid or expired session") from error


def current_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> dict:
    """FastAPI dependency: any signed-in user (owner or viewer)."""
    if credentials is None:
        raise HTTPException(401, "Sign in required")
    return decode_jwt(credentials.credentials)


def require_owner(user: dict = Depends(current_user)) -> dict:
    """FastAPI dependency: only the owner may approve or start work."""
    if user["role"] != "owner":
        raise HTTPException(403, "Only the owner can do this")
    return user
