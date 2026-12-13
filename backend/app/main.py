import asyncio
import uuid
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import (
    agent_platform,
    auth,
    conflicts,
    decisions,
    discussions,
    execution,
    git_prs,
    intents,
    invites,
    orgs_projects,
    platform,
    project_state,
    sessions,
    tutorial,
)
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.security import decode_access_token
from app.services.claims import drift_watcher
from app.services.realtime import ws_manager
from app.services.worker import execution_worker

configure_logging()
settings = get_settings()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    ws_manager.bind_loop(asyncio.get_running_loop())
    from app.services.conflict_outcome import run_backfill

    run_backfill()  # sessions settled before outcomes were announced hear them once
    if settings.execution_worker_enabled:
        execution_worker.start()
        drift_watcher.start()
    yield
    drift_watcher.stop()
    execution_worker.stop()
    from app.services.opencode_session import shutdown_all

    shutdown_all()  # the per-project opencode servers would otherwise outlive a reload


app = FastAPI(
    lifespan=lifespan,
    title="CrowdCode API",
    version="1.0.0",
    description="AI-Native Collaborative Software Development & Intent Orchestration Platform",
)

origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=origins or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

prefix = settings.api_v1_prefix
app.include_router(auth.router, prefix=prefix)
app.include_router(orgs_projects.router, prefix=prefix)
app.include_router(intents.router, prefix=prefix)
app.include_router(conflicts.router, prefix=prefix)
app.include_router(discussions.router, prefix=prefix)
app.include_router(decisions.router, prefix=prefix)
app.include_router(project_state.router, prefix=prefix)
app.include_router(execution.router, prefix=prefix)
app.include_router(git_prs.router, prefix=prefix)
app.include_router(platform.router, prefix=prefix)
app.include_router(agent_platform.router, prefix=prefix)
app.include_router(sessions.router, prefix=prefix)
app.include_router(tutorial.router, prefix=prefix)
app.include_router(invites.router, prefix=prefix)


@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "crowdcode-backend",
        "version": "1.0.0",
        "execution_worker": {
            "enabled": settings.execution_worker_enabled,
            "running": execution_worker.running,
            "processed": execution_worker.processed,
            "last_error": execution_worker.last_error,
        },
        "drift_watcher": {"running": drift_watcher.running, "ticks": drift_watcher.ticks, "last_error": drift_watcher.last_error},
    }


@app.websocket("/ws/projects/{project_id}")
async def project_websocket(websocket: WebSocket, project_id: str, token: str = ""):
    payload = decode_access_token(token) if token else None
    if not payload:
        await websocket.close(code=4401)
        return
    try:
        uuid.UUID(project_id)
    except ValueError:
        await websocket.close(code=4400)
        return

    await ws_manager.connect(project_id, websocket)
    try:
        while True:
            # Keep-alive / echo ping
            data = await websocket.receive_text()
            if data == "ping":
                await websocket.send_text('{"event":"pong"}')
    except WebSocketDisconnect:
        await ws_manager.disconnect(project_id, websocket)
