from __future__ import annotations

import importlib.util
from pathlib import Path


_SERVER_PATH = Path(__file__).resolve().parents[1] / "local-dash" / "log_server.py"
_SPEC = importlib.util.spec_from_file_location("local_dash_log_server", _SERVER_PATH)
if _SPEC is None or _SPEC.loader is None:
    raise RuntimeError(f"Impossible de charger {_SERVER_PATH}")

_MODULE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MODULE)

PORT = _MODULE.PORT
sio = _MODULE.sio
app = _MODULE.app
asgi_app = _MODULE.asgi_app
emit_app_log = _MODULE.emit_app_log
emit_thread_log = _MODULE.emit_thread_log
update_stats = _MODULE.update_stats


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(asgi_app, host="0.0.0.0", port=PORT)
