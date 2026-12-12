"""FastAPI service. Run: uvicorn tracewise.api:app --port 8000 (docs at /docs)."""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import UTC, datetime

from fastapi import (
    Depends,
    FastAPI,
    HTTPException,
    WebSocket,
    WebSocketDisconnect,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from .auth import (
    create_token,
    decode_token,
    get_current_user,
    require_operator,
    seed_demo_users,
    verify_password,
)
from .config import CORS_ORIGINS, resolve_benchmark_path
from .database import Base, engine, session_scope
from .models import Evidence as EvidenceModel
from .models import Incident, User
from .pipeline import run_scenario
from .simulator import FAULTS
from .streaming import ScenarioManager

app = FastAPI(title="TraceWise AI", version="1.1.0")
STATIC = __import__("pathlib").Path(__file__).parent / "static"
scenario_manager = ScenarioManager(
    tick_interval=float(__import__("os").getenv("TRACEWISE_TICK_INTERVAL", "1.0"))
)

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request


class JsonFormatter(logging.Formatter):
    def format(self, record):
        import json as json_module

        return json_module.dumps(
            {
                "level": record.levelname,
                "logger": record.name,
                "message": record.getMessage(),
            }
        )


_handler = logging.StreamHandler()
_handler.setFormatter(JsonFormatter())
logging.getLogger("tracewise").handlers[:] = [_handler]
logging.getLogger("tracewise").setLevel(logging.INFO)
_tracewise_log = logging.getLogger("tracewise")


class MutationRateLimit(BaseHTTPMiddleware):
    def __init__(self, app):
        super().__init__(app)
        self.window = 60
        self.limit = int(os.getenv("TRACEWISE_MUTATION_RATE_LIMIT", "30"))
        self.hits: dict[str, list[float]] = {}

    async def dispatch(self, request: Request, call_next):
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            key = request.client.host if request.client else "unknown"
            now = time.time()
            recent = [
                stamp for stamp in self.hits.get(key, []) if now - stamp < self.window
            ]
            if len(recent) >= self.limit:
                raise HTTPException(
                    status_code=429, detail="mutation rate limit exceeded"
                )
            recent.append(now)
            self.hits[key] = recent
        return await call_next(request)


class RequestGuard(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        content_length = request.headers.get("content-length")
        if content_length and int(content_length) > int(
            os.getenv("TRACEWISE_MAX_REQUEST_BYTES", "1048576")
        ):
            raise HTTPException(status_code=413, detail="request too large")
        response = await call_next(request)
        return response


app.add_middleware(MutationRateLimit)
app.add_middleware(RequestGuard)
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key"],
)


@app.on_event("startup")
def startup() -> None:
    Base.metadata.create_all(bind=engine)
    seed_demo_users()


@app.on_event("shutdown")
async def shutdown() -> None:
    await scenario_manager.shutdown()


class LoginReq(BaseModel):
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=1024)


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str
    username: str


@app.post("/api/auth/login", response_model=LoginResponse)
def login(req: LoginReq):
    with session_scope() as db:
        user = db.query(User).filter(User.username == req.username).first()
        if user is None or not verify_password(req.password, user.password_hash):
            raise HTTPException(status_code=401, detail="invalid credentials")
    return LoginResponse(
        access_token=create_token(user.id, user.username, user.role),
        role=user.role,
        username=user.username,
    )


@app.get("/api/auth/me")
def auth_me(user=Depends(get_current_user)):
    return user


class ScenarioReq(BaseModel):
    fault: str | None = Field(
        default="payment_latency", description="fault type or null for normal traffic"
    )
    seed: int = Field(default=7, ge=0, le=10_000_000)
    burst: bool = False
    severity: float = Field(default=1.0, ge=0.15, le=1.0)
    tick_interval: float | None = Field(default=None, gt=0, le=60)


@app.get("/api/health")
def health():
    return {"status": "ok", "synthetic": True, "database": "connected"}


@app.get("/api/faults")
def faults():
    return FAULTS


@app.post("/api/scenarios/start")
async def start_scenario(req: ScenarioReq, _=Depends(require_operator)):
    try:
        return await scenario_manager.start(
            req.fault, req.seed, req.burst, req.severity, req.tick_interval
        )
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(
            status_code=409 if isinstance(exc, RuntimeError) else 422, detail=str(exc)
        )


@app.post("/api/scenarios/stop")
async def stop_scenario(_=Depends(require_operator)):
    return await scenario_manager.stop()


@app.get("/api/scenarios/status")
def scenario_status():
    return scenario_manager.get_status()


@app.websocket("/ws/tracewise")
async def tracewise_websocket(websocket: WebSocket, token: str | None = None):
    if token is None or decode_token(token) is None:
        await websocket.close(code=4401)
        return
    await websocket.accept()
    queue = scenario_manager.subscribe()
    try:
        while True:
            event = await queue.get()
            await websocket.send_json(event)
    except WebSocketDisconnect:
        pass
    finally:
        scenario_manager.unsubscribe(queue)


@app.post("/api/scenario")
def scenario(req: ScenarioReq, _=Depends(require_operator)):
    try:
        return run_scenario(req.fault, req.seed, req.burst, req.severity)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.get("/api/incidents")
def incidents():
    with session_scope() as db:
        rows = db.query(Incident).order_by(Incident.created_at.desc()).all()
        return [
            dict(
                id=r.id,
                scenario_run_id=r.scenario_run_id,
                detected_at=r.detected_at,
                last_alert=r.last_alert,
                severity=r.severity,
                status=r.status,
                affected=r.affected,
                suspects=r.suspects,
            )
            for r in rows
        ]


@app.post("/api/incidents/{iid}/{action}")
def transition(iid: str, action: str, _=Depends(require_operator)):
    states = {"ack": "acknowledged", "resolve": "resolved"}
    if action not in states:
        raise HTTPException(status_code=422, detail="action must be ack or resolve")
    with session_scope() as db:
        row = db.query(Incident).filter(Incident.id == iid).first()
        if row is None:
            raise HTTPException(status_code=404, detail="unknown incident")
        row.status = states[action]
        row.updated_at = datetime.now(UTC)
        db.flush()
        return dict(
            id=row.id,
            scenario_run_id=row.scenario_run_id,
            detected_at=row.detected_at,
            last_alert=row.last_alert,
            severity=row.severity,
            status=row.status,
            affected=row.affected,
            suspects=row.suspects,
        )


@app.get("/api/incidents/{iid}/evidence")
def incident_evidence(iid: str):
    with session_scope() as db:
        rows = (
            db.query(EvidenceModel)
            .filter(EvidenceModel.incident_id == iid)
            .order_by(EvidenceModel.rank)
            .all()
        )
        if not rows:
            raise HTTPException(
                status_code=404, detail="unknown incident or no evidence"
            )
        return [
            {
                "evidence_id": r.evidence_id,
                "service": r.service,
                "rank": r.rank,
                "score": r.score,
                "components": r.components,
                "payload": r.payload,
            }
            for r in rows
        ]


@app.get("/api/incidents/{iid}/summary")
def incident_summary(iid: str):
    evidence = incident_evidence(iid)
    sentences = [
        f"Ranked evidence references {row['evidence_id']}: {row['service']} had a score of {row['score']:.2f}."
        for row in evidence
    ]
    return {
        "synthetic": True,
        "summaries": sentences,
        "note": "Template summary; no LLM key used. Heuristic ranking, not causal proof.",
    }


@app.get("/api/benchmark")
def benchmark():
    path = resolve_benchmark_path()
    if not path.exists():
        raise HTTPException(
            status_code=404, detail="run `python -m tracewise.benchmark` first"
        )
    return json.loads(path.read_text())


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")
