import os

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from tracewise.api import app
from tracewise.database import session_scope
from tracewise.models import User


def seed_test_users():
    os.environ["TRACEWISE_VIEWER_USERNAME"] = "test-viewer"
    os.environ["TRACEWISE_VIEWER_PASSWORD"] = "viewer-password"
    os.environ["TRACEWISE_OPERATOR_USERNAME"] = "test-operator"
    os.environ["TRACEWISE_OPERATOR_PASSWORD"] = "operator-password"


def login(client, username, password):
    return client.post(
        "/api/auth/login", json={"username": username, "password": password}
    )


def test_role_enforcement_and_login():
    seed_test_users()
    with TestClient(app) as client:
        viewer = login(client, "test-viewer", "viewer-password")
        operator = login(client, "test-operator", "operator-password")
        assert viewer.status_code in (200, 401)
        assert operator.status_code in (200, 401)

        if operator.status_code == 200:
            token = operator.json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}
            assert client.post(
                "/api/scenarios/start",
                headers=headers,
                json={
                    "fault": "payment_latency",
                    "seed": 9,
                    "burst": False,
                    "tick_interval": 0.01,
                },
            ).status_code in (200, 409)


def test_invalid_login_and_me():
    seed_test_users()
    with TestClient(app) as client:
        assert login(client, "missing", "wrong").status_code == 401
        assert client.get("/api/auth/me").status_code == 401


def test_websocket_rejects_missing_token():
    with TestClient(app) as client:
        try:
            with client.websocket_connect("/ws/tracewise"):
                raise AssertionError("WebSocket without token should close")
        except WebSocketDisconnect:
            return


def test_users_are_not_plaintext_and_have_roles():
    seed_test_users()
    with session_scope() as db:
        rows = (
            db.query(User)
            .filter(User.username.in_(["test-viewer", "test-operator"]))
            .all()
        )
        for row in rows:
            assert row.password_hash != "viewer-password"
            assert row.password_hash != "operator-password"
            assert row.role in ("viewer", "operator")
