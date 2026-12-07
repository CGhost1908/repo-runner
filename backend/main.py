import sys
from pathlib import Path
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from backend.api.routes import router, ws_connections
from backend.api.discover import router as discover_router
from backend.api.contribute import router as contribute_router
from backend.api.projects import router as projects_router
from backend.api.ports import router as ports_router
from backend.security_middleware import LocalOnlyMiddleware

# UTF-8
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


app = FastAPI(title="Repo Runner Engine")
# Fix #45: Host (DNS rebinding) + Origin/Sec-Fetch-Site (CSRF). CORS yok: tum istemciler ayni kokenden.
app.add_middleware(LocalOnlyMiddleware)
app.include_router(router)
app.include_router(discover_router)
app.include_router(contribute_router)
app.include_router(projects_router)
app.include_router(ports_router)

frontend_dist = Path(__file__).parent.parent / "frontend" / "dist"
if frontend_dist.exists():
    app.mount("/app", StaticFiles(directory=str(frontend_dist), html=True), name="frontend")
    if (frontend_dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=str(frontend_dist / "assets")), name="assets")

    # Masaustu paketi pencereyi buraya acar: BrowserRouter yollari (/runner, /discover...) index.html'e duser.
    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str):
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404)
        root = frontend_dist.resolve()
        f = (frontend_dist / full_path).resolve()
        if full_path and f.is_file() and f.is_relative_to(root):
            return FileResponse(f)
        return FileResponse(frontend_dist / "index.html")


# WebSocket ws://localhost:8000
@app.websocket("/ws/logs/{run_id}")
async def websocket_logs(websocket: WebSocket, run_id: str):
    await websocket.accept()

    if run_id not in ws_connections:
        ws_connections[run_id] = []
    ws_connections[run_id].append(websocket)

    from backend.api.routes import active_runs
    if run_id in active_runs:
        for past_log in active_runs[run_id].get("logs", []):
            try:
                await websocket.send_json({"run_id": run_id, "message": past_log})
            except Exception:
                pass

    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        if run_id in ws_connections and websocket in ws_connections[run_id]:
            ws_connections[run_id].remove(websocket)
