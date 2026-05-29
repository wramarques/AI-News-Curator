from __future__ import annotations

import json
import logging
import os
import string
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from typing import Annotated, Dict, Optional, Set

import jwt
from dotenv import load_dotenv
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse, RedirectResponse
from pydantic import AnyHttpUrl, BaseModel, Field, ValidationError, field_validator

from buzz_weekly_crew.models import FeedbackToken
from buzz_weekly_crew.tools import tools_classifier, tools_project

load_dotenv()

# ===================== Logging =====================
LOG_LEVEL = os.environ.get("URLSHORT_LOG_LEVEL", "INFO").upper()
logging.basicConfig(
    level=getattr(logging, LOG_LEVEL, logging.INFO),
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("buzz-crew-api")

try:
    import faulthandler, signal
    faulthandler.enable()
    try:
        faulthandler.register(signal.SIGUSR1)
    except Exception:
        pass
except Exception:
    pass

# ===================== Config =====================
JWT_SECRET = os.getenv("JWT_SECRET", "")
CLASSIFIER_BASE_URL = os.getenv("CLASSIFIER_BASE_URL", "")

DATA_DIR = os.environ.get("DIR_URL_SHORTENER", "./data")
DB_FILENAME = os.environ.get("FILE_URL_SHORTENER", "short_urls.json")
DB_PATH = os.path.join(DATA_DIR, DB_FILENAME)
URLSHORT_BASE_URL = os.environ.get("URLSHORT_BASE_URL", "http://localhost:8000/s")

_API_KEYS: Set[str] = {
    k.strip()
    for k in os.environ.get("API_KEY_URL_SHORTENER_AUTORIZED", "").split(",")
    if k.strip()
}

# ===================== URL Shortener — Modèles =====================
class CreateRequest(BaseModel):
    url: AnyHttpUrl = Field(..., description="URL longue à raccourcir")
    alias: Optional[str] = Field(None, pattern=r"^[a-zA-Z0-9-_]{3,30}$")
    ttl_seconds: Optional[int] = Field(None, ge=60, le=31536000)
    expires_at: Optional[str] = Field(None)

    @field_validator("expires_at")
    @classmethod
    def _validate_expires_at(cls, v):
        if v is None:
            return v
        try:
            vv = v[:-1] + "+00:00" if v.endswith("Z") else v
            datetime.fromisoformat(vv)
        except Exception:
            raise ValueError("expires_at doit être au format ISO 8601 (ex: 2026-01-01T00:00:00Z)")
        return v

    def compute_expires_at_iso(self) -> Optional[str]:
        if self.ttl_seconds and self.expires_at:
            raise ValueError("Spécifiez soit ttl_seconds soit expires_at, pas les deux.")
        if self.ttl_seconds:
            return (datetime.now(timezone.utc) + timedelta(seconds=self.ttl_seconds)).isoformat()
        if self.expires_at:
            v = self.expires_at
            if v.endswith("Z"):
                v = v[:-1] + "+00:00"
            return datetime.fromisoformat(v).astimezone(timezone.utc).isoformat()
        return None


class CreateResponse(BaseModel):
    short_url: str
    code: str
    alias_used: bool
    expires_at: Optional[str] = None


class UrlEntry(BaseModel):
    long_url: AnyHttpUrl
    created_at: str
    clicks: int = 0
    alias: Optional[str] = None
    expires_at: Optional[str] = None


class DetailResponse(UrlEntry):
    code: str
    short_url: str
    expired: bool


# ===================== URL Shortener — Persistance =====================
_lock = threading.RLock()
_db: Dict[str, UrlEntry] = {}
_alias_index: Dict[str, str] = {}
_meta: Dict[str, int] = {"counter": 1}


def _ensure_data_dir_ready(raise_runtime: bool = False, raise_http: bool = False) -> None:
    try:
        if not os.path.isdir(DATA_DIR):
            os.makedirs(DATA_DIR, exist_ok=True)
            logger.info("Created data directory: %s", DATA_DIR)
        fd, tmp_path = tempfile.mkstemp(prefix=".__probe_", dir=DATA_DIR)
        os.close(fd)
        os.remove(tmp_path)
    except Exception as e:
        logger.exception("DATA_DIR not ready: %s", DATA_DIR)
        if raise_http:
            raise HTTPException(status_code=500, detail=f"Dossier de données inaccessible: {DATA_DIR}") from e
        if raise_runtime:
            raise RuntimeError(f"Dossier de données inaccessible: {DATA_DIR}") from e
        raise


def _atomic_write_json(path: str, data: dict):
    _ensure_data_dir_ready()
    tmp_fd, tmp_path = tempfile.mkstemp(prefix="urls_", suffix=".json", dir=DATA_DIR)
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, default=str)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, path)
    finally:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass


def save_db():
    with _lock:
        payload = {
            "meta": dict(_meta),
            "urls": {code: entry.model_dump(mode="json") for code, entry in _db.items()},
            "aliases": dict(_alias_index),
        }
    _atomic_write_json(DB_PATH, payload)


def load_db():
    _ensure_data_dir_ready(raise_runtime=True)
    if not os.path.exists(DB_PATH):
        save_db()
        return
    with open(DB_PATH, "r", encoding="utf-8") as f:
        raw = json.load(f)
    with _lock:
        _meta.clear()
        _meta.update(raw.get("meta", {"counter": 1}))
        _db.clear()
        for code, entry in raw.get("urls", {}).items():
            _db[code] = UrlEntry(**entry)
        _alias_index.clear()
        _alias_index.update(raw.get("aliases", {}))
    logger.info("Database loaded: %d urls, %d aliases", len(_db), len(_alias_index))


_ALPHABET = string.digits + string.ascii_letters


def _to_base62(n: int) -> str:
    if n == 0:
        return "0"
    s, b = [], len(_ALPHABET)
    while n > 0:
        n, r = divmod(n, b)
        s.append(_ALPHABET[r])
    return "".join(reversed(s))


def new_code() -> str:
    with _lock:
        c = _meta.get("counter", 1)
        code = _to_base62(c)
        _meta["counter"] = c + 1
        return code


def _is_expired(entry: UrlEntry) -> bool:
    if not entry.expires_at:
        return False
    try:
        expires = entry.expires_at[:-1] + "+00:00" if entry.expires_at.endswith("Z") else entry.expires_at
        return datetime.now(timezone.utc) >= datetime.fromisoformat(expires).astimezone(timezone.utc)
    except Exception:
        return True


def require_api_key(x_api_key: Annotated[Optional[str], Header(alias="X-API-Key")] = None):
    if not _API_KEYS:
        raise HTTPException(status_code=503, detail="Clé API non configurée côté serveur.")
    if not x_api_key or x_api_key not in _API_KEYS:
        raise HTTPException(status_code=401, detail="API key manquante ou invalide.")
    return True


# ===================== App =====================
@asynccontextmanager
async def lifespan(app: FastAPI):
    _ensure_data_dir_ready(raise_runtime=True)
    load_db()
    yield


app = FastAPI(title="Buzz Weekly Crew API", version="1.0.0", lifespan=lifespan)


@app.get("/", tags=["health"])
def root():
    try:
        _ensure_data_dir_ready(raise_http=True)
        writable = True
    except HTTPException:
        writable = False
    with _lock:
        stored = len(_db)
    return {
        "service": "buzz-crew-api",
        "urlshort_base_url": URLSHORT_BASE_URL,
        "stored_urls": stored,
        "data_dir": DATA_DIR,
        "data_dir_writable": writable,
    }


# ===================== Routes /feedback =====================

@app.get("/feedback/ping", tags=["feedback"])
def feedback_ping():
    return {"ok": True}


@app.get("/feedback/conf", tags=["feedback"])
def feedback_conf(add_or_exclude: str):
    return {"done": True, "add_or_exclude": add_or_exclude}


@app.get("/feedback/vote", tags=["feedback"])
async def feedback_vote(t: str, request: Request):
    try:
        payload = jwt.decode(
            t, JWT_SECRET, algorithms=["HS256"],
            options={"verify_exp": False},
            leeway=3600,
        )
    except jwt.InvalidTokenError as e:
        raise HTTPException(status_code=400, detail=f"Token invalide: {e}")

    try:
        token = FeedbackToken.model_validate(payload)
    except ValidationError as e:
        raise HTTPException(status_code=400, detail={"validation_errors": e.errors()})

    PROJECT_ROOT = tools_project.find_project_root()
    tools_classifier.add_user_moderation(
        cache_article_item=str(PROJECT_ROOT / token.cache_article_item_dir),
        cache_classifier_dir=str(PROJECT_ROOT / token.cache_classifier_dir),
        article_hash=token.hash,
        add_or_exclude=token.add_or_exclude,
    )

    return RedirectResponse(
        url=f"{CLASSIFIER_BASE_URL}/feedback/conf?add_or_exclude={token.add_or_exclude}",
        status_code=302,
    )


# ===================== Routes /s (URL Shortener) =====================

@app.post("/s/shorten", response_model=CreateResponse, tags=["shortener"])
def create_short(req: CreateRequest, _: bool = Depends(require_api_key)):
    try:
        expires_at_iso = req.compute_expires_at_iso()
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    alias_used = False
    with _lock:
        if req.alias:
            alias_key = req.alias.lower()
            if alias_key in _alias_index:
                code_existing = _alias_index[alias_key]
                entry = _db[code_existing]
                if str(entry.long_url) == str(req.url):
                    if expires_at_iso:
                        entry.expires_at = expires_at_iso
                        _db[code_existing] = entry
                        save_db()
                    return CreateResponse(
                        short_url=f"{URLSHORT_BASE_URL}/{code_existing}",
                        code=code_existing,
                        alias_used=True,
                        expires_at=entry.expires_at,
                    )
                raise HTTPException(status_code=409, detail="Alias déjà utilisé.")
            alias_used = True

        if not req.alias:
            for code, entry in _db.items():
                if str(entry.long_url) == str(req.url):
                    if expires_at_iso:
                        entry.expires_at = expires_at_iso
                        _db[code] = entry
                        save_db()
                    return CreateResponse(
                        short_url=f"{URLSHORT_BASE_URL}/{code}",
                        code=code,
                        alias_used=False,
                        expires_at=entry.expires_at,
                    )

        code = req.alias.lower() if req.alias else new_code()
        while code in _db:
            code = new_code()

        _db[code] = UrlEntry(
            long_url=req.url,
            created_at=datetime.now(timezone.utc).isoformat(),
            clicks=0,
            alias=req.alias.lower() if req.alias else None,
            expires_at=expires_at_iso,
        )
        if req.alias:
            _alias_index[req.alias.lower()] = code
        save_db()

    return CreateResponse(
        short_url=f"{URLSHORT_BASE_URL}/{code}",
        code=code,
        alias_used=alias_used,
        expires_at=expires_at_iso,
    )


@app.get("/s/api/{code}", response_model=DetailResponse, tags=["shortener"])
def details(code: str, _: bool = Depends(require_api_key)):
    with _lock:
        real_code = code if code in _db else _alias_index.get(code.lower())
        if real_code is None:
            raise HTTPException(status_code=404, detail="Lien introuvable")
        entry = _db[real_code]
        return DetailResponse(
            **entry.model_dump(),
            code=real_code,
            short_url=f"{URLSHORT_BASE_URL}/{real_code}",
            expired=_is_expired(entry),
        )


@app.get("/s/{code}", include_in_schema=False)
def follow(code: str):
    with _lock:
        entry = _db.get(code)
        if not entry:
            mapped = _alias_index.get(code.lower())
            if mapped:
                entry = _db.get(mapped)
                code = mapped
    if not entry:
        raise HTTPException(status_code=404, detail="Lien introuvable")

    if _is_expired(entry):
        return JSONResponse(
            status_code=410,
            content={"detail": "Lien expiré", "code": code, "short_url": f"{URLSHORT_BASE_URL}/{code}"},
        )

    with _lock:
        entry.clicks += 1
        _db[code] = entry
    save_db()

    return RedirectResponse(str(entry.long_url), status_code=status.HTTP_307_TEMPORARY_REDIRECT)
