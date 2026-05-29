"""
Smoke tests — API unifiée (src/api/main.py)

Couvrent les chemins nominaux et les cas d'erreur de base sans dépendances externes.
Aucun serveur ne doit tourner : TestClient exécute l'app ASGI in-process.
"""

import os
import pytest
from starlette.testclient import TestClient


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    """
    Client HTTP in-process. Isole la base de données du raccourcisseur
    dans un répertoire temporaire pour éviter les effets de bord entre runs.
    """
    data_dir = str(tmp_path_factory.mktemp("short_urls"))
    os.environ["DIR_URL_SHORTENER"] = data_dir
    os.environ.setdefault("JWT_SECRET", "test-secret")
    os.environ.setdefault("API_KEY_URL_SHORTENER_AUTORIZED", "test-key-123")
    os.environ.setdefault("CLASSIFIER_BASE_URL", "http://localhost:8004/feedback")

    from api.main import app
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c


# ──────────────────────────────────────────────
# Health
# ──────────────────────────────────────────────

def test_health(client):
    r = client.get("/")
    assert r.status_code == 200
    body = r.json()
    assert body["service"] == "buzz-crew-api"
    assert "stored_urls" in body
    assert "data_dir_writable" in body


def test_openapi_available(client):
    r = client.get("/openapi.json")
    assert r.status_code == 200
    assert "paths" in r.json()


# ──────────────────────────────────────────────
# /feedback
# ──────────────────────────────────────────────

def test_feedback_ping(client):
    r = client.get("/feedback/ping")
    assert r.status_code == 200
    assert r.json() == {"ok": True}


def test_feedback_conf(client):
    r = client.get("/feedback/conf?add_or_exclude=1")
    assert r.status_code == 200
    assert r.json() == {"done": True, "add_or_exclude": "1"}


def test_feedback_vote_missing_token(client):
    r = client.get("/feedback/vote")
    assert r.status_code == 422  # paramètre `t` obligatoire manquant


def test_feedback_vote_invalid_token(client):
    r = client.get("/feedback/vote?t=not-a-valid-jwt")
    assert r.status_code == 400
    assert "Token invalide" in r.json()["detail"]


# ──────────────────────────────────────────────
# /s — URL Shortener
# ──────────────────────────────────────────────

def test_shorten_no_auth(client):
    r = client.post("/s/shorten", json={"url": "https://example.com"})
    assert r.status_code == 401


def test_shorten_invalid_url(client):
    r = client.post(
        "/s/shorten",
        json={"url": "not-a-url"},
        headers={"X-API-Key": "test-key-123"},
    )
    assert r.status_code == 422


def test_shorten_and_follow(client):
    r = client.post(
        "/s/shorten",
        json={"url": "https://example.com/article-test"},
        headers={"X-API-Key": "test-key-123"},
    )
    assert r.status_code == 200
    body = r.json()
    assert "short_url" in body
    assert "code" in body

    code = body["code"]
    r2 = client.get(f"/s/{code}", follow_redirects=False)
    assert r2.status_code == 307
    assert r2.headers["location"] == "https://example.com/article-test"


def test_shorten_idempotent(client):
    """Raccourcir deux fois la même URL retourne le même code."""
    url = "https://example.com/idempotent-test"
    headers = {"X-API-Key": "test-key-123"}
    r1 = client.post("/s/shorten", json={"url": url}, headers=headers)
    r2 = client.post("/s/shorten", json={"url": url}, headers=headers)
    assert r1.status_code == r2.status_code == 200
    assert r1.json()["code"] == r2.json()["code"]


def test_follow_not_found(client):
    r = client.get("/s/code-inexistant", follow_redirects=False)
    assert r.status_code == 404


def test_details_requires_auth(client):
    r = client.get("/s/api/anycode")
    assert r.status_code == 401


def test_alias_collision(client):
    headers = {"X-API-Key": "test-key-123"}
    alias = "monalias"
    client.post("/s/shorten", json={"url": "https://example.com/url1", "alias": alias}, headers=headers)
    r = client.post("/s/shorten", json={"url": "https://example.com/url2", "alias": alias}, headers=headers)
    assert r.status_code == 409
