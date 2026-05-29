"""
Smoke tests — Scrapers API (src/scrapers/api.py)

Les run_site() des extracteurs sont mockés : aucun Selenium, réseau ou fichier
de config réel n'est nécessaire. Les tests vérifient la mécanique API (routing,
cycle de vie des jobs, modes sync/async) indépendamment des scrapers eux-mêmes.
"""

import json
import os
import time
import pytest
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
            "cache_news_dir": "cache/TEST/news",
        }
    ]
}

FAKE_RESULT = RunResult(articles_count=7, cache_dir="cache/TEST")


@pytest.fixture(scope="module")
def client(tmp_path_factory, patch_db_layer):
    config_file = tmp_path_factory.mktemp("config") / "config.json"
    config_file.write_text(json.dumps(FAKE_CONFIG), encoding="utf-8")
    os.environ["CONFIG_PATH_FILE"] = str(config_file)

    # Réinitialise le store in-memory entre les modules de test
    patch_db_layer._store.clear()

    from scrapers.api import app
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c


# ── Health ────────────────────────────────────────────────────────────────

def test_health(client):
    r = client.get("/")
    assert r.status_code == 200
    body = r.json()
    assert body["service"] == "buzz-crew-scrapers-api"
    assert "total_jobs" in body
    assert "jobs_by_status" in body


def test_openapi_available(client):
    r = client.get("/openapi.json")
    assert r.status_code == 200
    paths = r.json()["paths"]
    assert "/scrapers/bing/run" in paths
    assert "/scrapers/feed/run" in paths
    assert "/scrapers/mastodon/run" in paths
    assert "/jobs/{job_id}" in paths


# ── Jobs — routes génériques ──────────────────────────────────────────────

def test_jobs_list_empty_initially(client):
    r = client.get("/jobs")
    assert r.status_code == 200
    assert isinstance(r.json(), list)


def test_job_not_found(client):
    r = client.get("/jobs/job-inexistant-000")
    assert r.status_code == 404


def test_jobs_purge(client):
    r = client.delete("/jobs/purge")
    assert r.status_code == 200
    assert "purged" in r.json()


# ── Bing ─────────────────────────────────────────────────────────────────

def test_bing_invalid_site(client):
    r = client.post("/scrapers/bing/run", json={"site_id": "SITE_INEXISTANT"})
    assert r.status_code == 404


def test_bing_sync(client):
    with patch("scrapers.bing.core.BingScraper.run", return_value=FAKE_RESULT):
        r = client.post("/scrapers/bing/run", json={"site_id": "TEST_SITE", "mode": "sync"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == JobStatus.success
    assert body["scraper"] == "bing"
    assert body["result"]["articles_count"] == 7
    assert body["started_at"] is not None
    assert body["finished_at"] is not None


def test_bing_async(client):
    with patch("scrapers.bing.core.BingScraper.run", return_value=FAKE_RESULT):
        r = client.post("/scrapers/bing/run", json={"site_id": "TEST_SITE", "mode": "async"})
    assert r.status_code == 200
    body = r.json()
    assert body["scraper"] == "bing"
    assert body["status"] in (JobStatus.pending, JobStatus.running, JobStatus.success)
    job_id = body["job_id"]

    # Polling jusqu'à completion (max 3s)
    for _ in range(10):
        r2 = client.get(f"/jobs/{job_id}")
        if r2.json()["status"] == JobStatus.success:
            break
        time.sleep(0.3)
    assert r2.json()["status"] == JobStatus.success


def test_bing_async_job_retrievable(client):
    """Le job créé apparaît dans GET /jobs."""
    with patch("scrapers.bing.core.BingScraper.run", return_value=FAKE_RESULT):
        r = client.post("/scrapers/bing/run", json={"site_id": "TEST_SITE", "mode": "sync"})
    job_id = r.json()["job_id"]

    jobs = client.get("/jobs?scraper=bing").json()
    assert any(j["job_id"] == job_id for j in jobs)


def test_bing_sync_failure(client):
    """Un run_site qui lève une exception → job failed."""
    with patch("scrapers.bing.core.BingScraper.run", side_effect=RuntimeError("Selenium crash")):
        r = client.post("/scrapers/bing/run", json={"site_id": "TEST_SITE", "mode": "sync"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == JobStatus.failed
    assert "Selenium crash" in body["error"]


# ── Feed ─────────────────────────────────────────────────────────────────

def test_feed_sync(client):
    with patch("scrapers.feed.core.FeedScraper.run", return_value=FAKE_RESULT):
        r = client.post("/scrapers/feed/run", json={"site_id": "TEST_SITE", "mode": "sync"})
    assert r.status_code == 200
    assert r.json()["status"] == JobStatus.success
    assert r.json()["scraper"] == "feed"


def test_feed_async(client):
    with patch("scrapers.feed.core.FeedScraper.run", return_value=FAKE_RESULT):
        r = client.post("/scrapers/feed/run", json={"site_id": "TEST_SITE", "mode": "async"})
    assert r.status_code == 200
    job_id = r.json()["job_id"]

    for _ in range(10):
        status = client.get(f"/jobs/{job_id}").json()["status"]
        if status == JobStatus.success:
            break
        time.sleep(0.3)
    assert status == JobStatus.success


# ── Mastodon ─────────────────────────────────────────────────────────────

def test_mastodon_sync(client):
    with patch("scrapers.mastodon.core.MastodonScraper.run", return_value=FAKE_RESULT):
        r = client.post("/scrapers/mastodon/run", json={"site_id": "TEST_SITE", "mode": "sync"})
    assert r.status_code == 200
    assert r.json()["status"] == JobStatus.success
    assert r.json()["scraper"] == "mastodon"


def test_mastodon_async(client):
    with patch("scrapers.mastodon.core.MastodonScraper.run", return_value=FAKE_RESULT):
        r = client.post("/scrapers/mastodon/run", json={"site_id": "TEST_SITE", "mode": "async"})
    assert r.status_code == 200
    job_id = r.json()["job_id"]

    for _ in range(10):
        status = client.get(f"/jobs/{job_id}").json()["status"]
        if status == JobStatus.success:
            break
        time.sleep(0.3)
    assert status == JobStatus.success


# ── Filtres GET /jobs ─────────────────────────────────────────────────────

def test_jobs_filter_by_scraper(client):
    jobs = client.get("/jobs?scraper=feed").json()
    assert all(j["scraper"] == "feed" for j in jobs)


def test_jobs_filter_by_status(client):
    jobs = client.get("/jobs?status=success").json()
    assert all(j["status"] == JobStatus.success for j in jobs)
