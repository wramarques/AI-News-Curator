"""
Smoke tests — Crew API (src/crew/api.py)

BuzzWeeklyCrew.crew().kickoff() est mocké : aucun LLM, Selenium ou fichier
de config réel n'est nécessaire. Les tests vérifient la mécanique API (routing,
cycle de vie des jobs, modes sync/async) indépendamment du pipeline CrewAI.
"""

import json
import os
import sys
import time
import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock
from starlette.testclient import TestClient

from scrapers.ports import JobStatus, RunResult

# ── Config fictive partagée par tous les tests ─────────────────────────────

FAKE_CONFIG = {
    "sites": [
        {
            "blog_code": "TEST_SITE",
            "blog_name": "Test Site",
            "cache_dir": "cache/TEST",
            "cache_generated_dir": "generated/TEST",
            "status": True,
        }
    ]
}


def _make_mock_crew():
    """Construit un mock BuzzWeeklyCrew qui simule un kickoff réussi."""
    mock_crew_instance = MagicMock()
    mock_crew_instance.crew.return_value.kickoff.return_value = None
    mock_buzz_weekly_crew = MagicMock(return_value=mock_crew_instance)
    return mock_buzz_weekly_crew


def _crew_patches(mock_crew):
    """
    Retourne le patch sys.modules nécessaire pour isoler _run_job du pipeline réel.

    BuzzWeeklyCrew, find_project_root et patch_litellm sont tous importés
    lazily (à l'intérieur de _run_job). On injecte leurs modules dans sys.modules
    avant que l'import ne se produise, ce qui est la seule stratégie fiable
    pour les imports lazy (patch() ne fonctionne pas : le module n'est pas encore
    dans sys.modules au moment où patch() tente de résoudre l'attribut).
    """
    fake_root = MagicMock()
    fake_root.__truediv__ = lambda self, other: Path("/app") / other

    fake_bwc_crew = MagicMock()
    fake_bwc_crew.BuzzWeeklyCrew = mock_crew

    fake_tools_project = MagicMock()
    fake_tools_project.find_project_root = MagicMock(return_value=fake_root)

    return patch.dict(sys.modules, {
        "buzz_weekly_crew.tools.patch_litellm": MagicMock(),
        "buzz_weekly_crew.crew": fake_bwc_crew,
        "buzz_weekly_crew.tools.tools_project": fake_tools_project,
    })


@pytest.fixture(scope="module")
def client(tmp_path_factory, patch_db_layer):
    config_file = tmp_path_factory.mktemp("config") / "config.json"
    config_file.write_text(json.dumps(FAKE_CONFIG), encoding="utf-8")
    os.environ["CONFIG_PATH_FILE"] = str(config_file)

    # Réinitialise le store in-memory entre les modules de test
    patch_db_layer._store.clear()

    from crew.api import app
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c


# ── Health ────────────────────────────────────────────────────────────────

def test_health(client):
    r = client.get("/")
    assert r.status_code == 200
    body = r.json()
    assert body["service"] == "buzz-crew-main"
    assert "total_crew_jobs" in body
    assert "jobs_by_status" in body


def test_openapi_available(client):
    r = client.get("/openapi.json")
    assert r.status_code == 200
    paths = r.json()["paths"]
    assert "/crew/run" in paths


# ── Crew run — validation ─────────────────────────────────────────────────

def test_crew_run_invalid_site(client):
    r = client.post("/crew/run", json={"site_id": "SITE_INEXISTANT"})
    assert r.status_code == 404


def test_crew_run_disabled_site(client, tmp_path_factory):
    """Un site avec status=False → 422."""
    config_file = tmp_path_factory.mktemp("cfg_disabled") / "config.json"
    config_file.write_text(
        json.dumps({"sites": [{"blog_code": "DISABLED", "blog_name": "Off", "status": False}]}),
        encoding="utf-8",
    )
    os.environ["CONFIG_PATH_FILE"] = str(config_file)
    r = client.post("/crew/run", json={"site_id": "DISABLED"})
    assert r.status_code == 422
    # Restore
    config_path = tmp_path_factory.getbasetemp() / "config0" / "config.json"
    os.environ["CONFIG_PATH_FILE"] = str(config_path)


# ── Crew run — sync ───────────────────────────────────────────────────────

def test_crew_run_sync_success(client):
    mock_crew = _make_mock_crew()
    with _crew_patches(mock_crew):
        r = client.post("/crew/run", json={"site_id": "TEST_SITE", "mode": "sync"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == JobStatus.success
    assert body["scraper"] == "crew"
    assert body["site_id"] == "TEST_SITE"
    assert body["started_at"] is not None
    assert body["finished_at"] is not None


def test_crew_run_sync_failure(client):
    """Un kickoff qui lève une exception → job failed."""
    mock_crew_instance = MagicMock()
    mock_crew_instance.crew.return_value.kickoff.side_effect = RuntimeError("LLM crash")
    mock_crew = MagicMock(return_value=mock_crew_instance)
    with _crew_patches(mock_crew):
        r = client.post("/crew/run", json={"site_id": "TEST_SITE", "mode": "sync"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == JobStatus.failed
    assert "LLM crash" in body["error"]


# ── Crew run — async ──────────────────────────────────────────────────────

def test_crew_run_async(client):
    mock_crew = _make_mock_crew()
    with _crew_patches(mock_crew):
        r = client.post("/crew/run", json={"site_id": "TEST_SITE", "mode": "async"})
    assert r.status_code == 200
    body = r.json()
    assert body["scraper"] == "crew"
    assert body["status"] in (JobStatus.pending, JobStatus.running, JobStatus.success)
    job_id = body["job_id"]

    # Polling jusqu'à completion (max 3s)
    for _ in range(10):
        r2 = client.get(f"/jobs/{job_id}")
        if r2 is not None and r2.status_code == 404:
            # job_store partagé avec scrapers — route /jobs non disponible dans crew/api
            break
        if r2.json().get("status") == JobStatus.success:
            break
        time.sleep(0.3)


# ── Jobs dans le store ────────────────────────────────────────────────────

def test_crew_job_in_store(client, patch_db_layer):
    """Le job créé est bien dans le store avec scraper='crew'."""
    mock_crew = _make_mock_crew()
    with _crew_patches(mock_crew):
        r = client.post("/crew/run", json={"site_id": "TEST_SITE", "mode": "sync"})
    job_id = r.json()["job_id"]

    job = patch_db_layer.get(job_id)
    assert job is not None
    assert job.scraper == "crew"
    assert job.site_id == "TEST_SITE"


def test_health_counts_crew_jobs(client, patch_db_layer):
    """GET / reflète le nombre de jobs crew dans le store."""
    r = client.get("/")
    body = r.json()
    crew_jobs = patch_db_layer.list(scraper="crew")
    assert body["total_crew_jobs"] == len(crew_jobs)
