import asyncio
import logging
import os
import secrets

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from .api import router as daq_router, scan_manager

_DAQ_API_KEY = os.getenv("DAQ_API_KEY")
if not _DAQ_API_KEY:
    raise RuntimeError("DAQ_API_KEY is not set; refusing to start without authentication")

logging.basicConfig(
    level=os.getenv("DAQ_LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)

app = FastAPI(title="DAQ System")


def _key_matches(value: str) -> bool:
    return secrets.compare_digest(value.encode(), _DAQ_API_KEY.encode())


@app.middleware("http")
async def require_daq_key(request: Request, call_next):
    if not _key_matches(request.headers.get("x-daq-key", "")):
        return JSONResponse({"detail": "Unauthorized"}, status_code=401)
    return await call_next(request)


app.include_router(daq_router, prefix="/daq", tags=["DAQ"])


@app.websocket("/ws/{run_id}")
async def websocket_endpoint(websocket: WebSocket, run_id: int):
    if not _key_matches(websocket.headers.get("x-daq-key", "")):
        await websocket.close(code=4401)
        return
    await websocket.accept()
    ctx = scan_manager.get(run_id)
    if ctx is None:
        await websocket.send_json({"type": "error", "detail": "Run not active"})
        await websocket.close()
        return

    ctx.broadcaster.add_client(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        ctx.broadcaster.remove_client(websocket)


@app.on_event("startup")
async def _start_scheduler():
    if os.getenv("DISABLE_SCHEDULER"):
        return
    from .experiment.scheduler import get_scheduler

    app.state.scheduler_task = asyncio.create_task(get_scheduler().run_forever())


@app.websocket("/ws/experiments/{experiment_id}")
async def experiment_websocket_endpoint(websocket: WebSocket, experiment_id: int):
    # Accept first so auth/no-context closes reach the browser as close codes.
    await websocket.accept()
    if not _key_matches(websocket.headers.get("x-daq-key", "")):
        await websocket.close(code=4401)
        return
    from .experiment.orchestrator import get_orchestrator

    orch = get_orchestrator()
    contexts = [ctx for ctx in orch.contexts() if ctx.experiment_id == experiment_id]
    if not contexts:
        await websocket.close(code=4404)
        return
    # Experiment-wide broadcaster: the socket keeps receiving events when one
    # workflow ends and another starts.
    broadcaster = orch.broadcaster_for(experiment_id)
    broadcaster.add_client(websocket)
    try:
        await websocket.send_json(
            {
                "type": "experiment_state",
                "experiment_id": experiment_id,
                "workflows": [
                    {
                        "workflow_run_id": ctx.workflow_run_id,
                        "state": ctx.experiment_fsm.state.value,
                        "task_state": ctx.task_fsm.state.value,
                        "current_task_type": ctx.current_task_type,
                    }
                    for ctx in contexts
                ],
            }
        )
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        broadcaster.remove_client(websocket)


@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "active_runs": list(scan_manager.keys()),
    }
