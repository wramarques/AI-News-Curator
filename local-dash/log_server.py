import os
import time
from pathlib import Path

from fastapi import Body, FastAPI
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
import socketio
from dotenv import load_dotenv

load_dotenv()
PORT = int(os.getenv("LOG_SERVER_PORT", "8002"))

sio = socketio.AsyncServer(async_mode="asgi", cors_allowed_origins="*")
app = FastAPI()

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
if TEMPLATES_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(TEMPLATES_DIR)), name="static")

asgi_app = socketio.ASGIApp(sio, app)

LOG_BLOCK_TTL_MINUTES = int(os.getenv("LOG_BLOCK_TTL_MINUTES", "30"))
logs = {
    "site_blocks": {},
    "stats": {},
    "thread_logs": {},
}


@app.get("/", response_class=HTMLResponse)
async def dashboard():
    dashboard_path = TEMPLATES_DIR / "log_dashboard.html"
    if dashboard_path.exists():
        with dashboard_path.open(encoding="utf-8") as f:
            return f.read()
    return "<h1>Dashboard indisponible</h1><p>Dossier templates introuvable.</p>"


@app.post("/emit_app_log")
async def emit_app_log_route(log: dict = Body(...)):
    await emit_app_log(log)
    return JSONResponse({"status": "ok", "log": log})


@sio.event
async def connect(sid, environ):
    print(f"Client connected: {sid}")
    await sio.emit("logs_update", logs, to=sid)


@sio.event
async def get_all_logs(sid):
    await sio.emit("logs_update", logs, to=sid)


@sio.event
async def disconnect(sid):
    print(f"Client disconnected: {sid}")


def _get_site_id(log):
    return str(log.get("site_id") or log.get("thread_id") or "default")


def _get_query(log):
    return str(log.get("query") or "default")


async def emit_app_log(log):
    site_id = _get_site_id(log)
    query = _get_query(log)
    now = time.time()

    if site_id not in logs["site_blocks"]:
        logs["site_blocks"][site_id] = {"queries": {}, "last_update": now}
    logs["site_blocks"][site_id]["last_update"] = now

    if query not in logs["site_blocks"][site_id]["queries"]:
        logs["site_blocks"][site_id]["queries"][query] = []

    logs["site_blocks"][site_id]["queries"][query].append(log)
    logs["site_blocks"][site_id]["queries"][query] = logs["site_blocks"][site_id]["queries"][query][-50:]

    await sio.emit("app_log_update", {"log": log, "site_id": site_id, "query": query, "stats": logs["stats"]})


def cleanup_old_blocks():
    now = time.time()
    ttl = LOG_BLOCK_TTL_MINUTES * 60
    to_delete = []
    for site_id, block in logs["site_blocks"].items():
        if now - block["last_update"] > ttl:
            to_delete.append(site_id)
    for site_id in to_delete:
        print(f"Nettoyage du bloc site {site_id}")
        del logs["site_blocks"][site_id]


def start_cleanup_thread():
    import threading

    def loop():
        while True:
            cleanup_old_blocks()
            time.sleep(60)

    t = threading.Thread(target=loop, daemon=True)
    t.start()


start_cleanup_thread()


async def emit_thread_log(thread_id, log):
    thread_id = str(thread_id)
    if thread_id not in logs["thread_logs"]:
        logs["thread_logs"][thread_id] = []
    logs["thread_logs"][thread_id].append(log)
    logs["thread_logs"][thread_id] = logs["thread_logs"][thread_id][-100:]
    await sio.emit("thread_log_update", {"thread_id": thread_id, "log": log, "stats": logs["stats"]})


async def update_stats(stats):
    logs["stats"] = stats
    await sio.emit("stats_update", stats)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(asgi_app, host="0.0.0.0", port=PORT)
