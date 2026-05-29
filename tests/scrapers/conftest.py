"""
Fixtures partagées pour tests/scrapers/.

Remplace le JobStore PostgreSQL par une implémentation in-memory
et neutralise les connexions DB (init_db, pg_log_handler) pour que
les smoke tests tournent sans infrastructure.
"""

import os
import pytest
from typing import List, Optional
from unittest.mock import patch

from scrapers.ports import Job, JobStatus, RunResult


class InMemoryJobStore:
    """Implémentation in-memory du JobStore — même interface que la version PG."""

    def __init__(self):
        self._store: dict[str, Job] = {}

    def create(self, job: Job) -> Job:
        self._store[job.job_id] = job
        return job

    def get(self, job_id: str) -> Optional[Job]:
        return self._store.get(job_id)

    def update(self, job: Job) -> Job:
        self._store[job.job_id] = job
        return job

    def list(self, scraper: Optional[str] = None, status: Optional[JobStatus] = None) -> List[Job]:
        jobs = list(self._store.values())
        if scraper:
            jobs = [j for j in jobs if j.scraper == scraper]
        if status:
            jobs = [j for j in jobs if j.status == status]
        return jobs

    def get_logs(self, job_id: str, limit: int = 500) -> List[dict]:
        return []

    def purge_expired(self, **kwargs) -> dict:
        return {"logs_deleted": 0, "jobs_deleted": 0}


# Instance partagée sur toute la session de test
_mem_store = InMemoryJobStore()


@pytest.fixture(autouse=True, scope="session")
def patch_db_layer():
    """
    Neutralise la couche PostgreSQL pour tous les tests du dossier scrapers/.

    - init_db / register_pg_handler → no-op
    - job_store → InMemoryJobStore dans tous les routers et l'api
    """
    os.environ.setdefault("SCRAPERS_DB_LOG_ENABLED", "false")
    os.environ.setdefault("POSTGRES_URL", "postgresql://test:test@localhost/test")

    with (
        patch("scrapers.db.init_db"),
        patch("scrapers.pg_log_handler.register_pg_handler"),
        patch("scrapers.bing.router.job_store", _mem_store),
        patch("scrapers.feed.router.job_store", _mem_store),
        patch("scrapers.mastodon.router.job_store", _mem_store),
        patch("scrapers.api.job_store", _mem_store),
    ):
        yield _mem_store
