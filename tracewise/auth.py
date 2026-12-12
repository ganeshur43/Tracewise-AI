"""JWT authentication and role enforcement for TraceWise AI."""

from __future__ import annotations

import os
import secrets
from datetime import UTC, datetime, timedelta

import bcrypt
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from .database import session_scope
from .models import User

JWT_SECRET = os.getenv("TRACEWISE_JWT_SECRET", "change-this-local-secret-for-dev")
JWT_TTL_MINUTES = int(os.getenv("TRACEWISE_JWT_TTL_MINUTES", "480"))
_bearer = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, password_hash: str) -> bool:
    return bcrypt.checkpw(password.encode(), password_hash.encode())


def create_token(user_id: str, username: str, role: str) -> str:
    payload = {
        "sub": user_id,
        "username": username,
        "role": role,
        "exp": datetime.now(UTC) + timedelta(minutes=JWT_TTL_MINUTES),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")


def seed_demo_users() -> None:
    entries = (
        ("TRACEWISE_VIEWER_USERNAME", "TRACEWISE_VIEWER_PASSWORD", "viewer"),
        ("TRACEWISE_OPERATOR_USERNAME", "TRACEWISE_OPERATOR_PASSWORD", "operator"),
    )
    with session_scope() as db:
        for username_env, password_env, role in entries:
            username = os.getenv(username_env)
            password = os.getenv(password_env)
            if not username or not password:
                continue
            existing = db.query(User).filter(User.username == username).first()
            if existing:
                continue
            db.add(
                User(
                    id=secrets.token_urlsafe(18),
                    username=username,
                    password_hash=hash_password(password),
                    role=role,
                )
            )


def decode_token(token: str):
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    with session_scope() as db:
        user = db.query(User).filter(User.id == payload["sub"]).first()
    if user is None:
        return None
    return {"id": user.id, "username": user.username, "role": user.role}


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
):
    if credentials is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "authentication required")
    try:
        payload = jwt.decode(credentials.credentials, JWT_SECRET, algorithms=["HS256"])
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid or expired token")
    with session_scope() as db:
        user = db.query(User).filter(User.id == payload["sub"]).first()
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "unknown user")
    return {"id": user.id, "username": user.username, "role": user.role}


def require_operator(user=Depends(get_current_user)):
    if user["role"] != "operator":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "operator role required")
    return user
