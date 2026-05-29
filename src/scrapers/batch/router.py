"""
Batch router — lance un scraper sur tous les sites actifs en une seule requête.

Routes:
  POST /scrapers/batch/run  → déclenche feed et/ou mastodon sur tous les sites actifs
"""

from __future__ import annotations

import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from scrapers.bing.core import BingScraper
from scrapers.feed.core import FeedScraper
from scrapers.mastodon.core import MastodonScraper
from scrapers.feed.core import load_site_config
from scrapers.job_lock import job_lock
from scrapers.job_store import job_store
from scrapers.pg_log_handler import clear_job_context, set_job_context
from scrapers.ports import Job, JobStatus, RunMode

router = APIRouter(prefix="/scrapers/batch", tags=["batch"])

_bing_scraper = BingScraper()
_feed_scraper = FeedScraper()
_mastodon_scraper = MastodonScraper()

_SCRAPERS = {
    "bing": _bing_scraper,
    "feed": _feed_scraper,
    "mastodon": _mastodon_scraper,
}


class BatchRunConfig(BaseModel):
    scrapers: List[str] = Field(
        default=["feed", "mastodon"],
        description="Liste des scrapers à exécuter : bing, feed, mastodon",
    )
    mode: RunMode = Field(
        RunMode.async_,
        description="sync = bloquant (attend tous les jobs), async = retourne immédiatement",
    )
    site_ids: Optional[List[str]] = Field(
        None,
        description="Liste de site_id à cibler (optionnel — tous les sites actifs par défaut)",
    )


class BatchRunResult(BaseModel):
    total: int
    skipped: List[str] = Field(default_factory=list, description="Jobs ignorés car déjà en cours (scraper/site_id)")
    jobs: List[Job]


def _load_all_active_sites() -> list[dict]:
    config_path = os.environ.get("CONFIG_PATH_FILE", "")
    if not config_path or not os.path.exists(config_path):
        raise RuntimeError(f"CONFIG_PATH_FILE introuvable : {config_path}")
    with open(config_path, encoding="utf-8") as f:
        data = json.load(f)
    return [s for s in data.get("sites", []) if s.get("status", True)]


def _run_job(job: Job, site_config: dict, scraper_name: str) -> None:
    set_job_context(job.job_id)
    if job_store.is_cancel_requested(job.job_id):
        job.status = JobStatus.cancelled
        job.error = "Annulé par l'utilisateur"
        job.finished_at = datetime.now(timezone.utc).isoformat()
        job_store.update(job)
        clear_job_context()
        job_lock.release(scraper_name, job.site_id)
        return

    job.status = JobStatus.running
    job.started_at = datetime.now(timezone.utc).isoformat()
    job_store.update(job)
    try:
        result = _SCRAPERS[scraper_name].run(site_config)
        if job_store.is_cancel_requested(job.job_id):
            job.status = JobStatus.cancelled
            job.error = "Annulé par l'utilisateur"
        else:
            job.status = JobStatus.success
            job.result = result
    except Exception as e:
        if job_store.is_cancel_requested(job.job_id):
            job.status = JobStatus.cancelled
            job.error = "Annulé par l'utilisateur"
        else:
            job.status = JobStatus.failed
            job.error = str(e)
    finally:
        job.cancel_requested = False
        job.finished_at = datetime.now(timezone.utc).isoformat()
        job_store.update(job)
        clear_job_context()
        job_lock.release(scraper_name, job.site_id)


@router.post("/run", response_model=BatchRunResult, summary="Lancer tous les scrapers sur tous les sites actifs")
def run_batch(config: BatchRunConfig):
    # Valider les scrapers demandés
    unknown = [s for s in config.scrapers if s not in _SCRAPERS]
    if unknown:
        raise HTTPException(status_code=422, detail=f"Scrapers inconnus : {unknown}. Valides : {list(_SCRAPERS)}")

    # Charger les sites
    try:
        all_sites = _load_all_active_sites()
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))

    # Filtrer par site_ids si fourni
    if config.site_ids:
        requested = set(config.site_ids)
        all_sites = [s for s in all_sites if s.get("blog_code") in requested]
        if not all_sites:
            raise HTTPException(status_code=404, detail=f"Aucun site actif trouvé parmi : {config.site_ids}")

    # Limiter la concurrence au nombre de slots browser disponibles
    max_concurrent = int(os.environ.get("BROWSER_POOL_MAX_INSTANCES", "3"))

    # Créer les jobs
    jobs: list[Job] = []
    pending: list[tuple[Job, dict, str]] = []  # (job, site_config, scraper_name)
    skipped: list[str] = []

    for site in all_sites:
        site_id = site.get("blog_code", "")
        for scraper_name in config.scrapers:
            if not job_lock.acquire(scraper_name, site_id):
                skipped.append(f"{scraper_name}/{site_id}")
                continue
            job = job_store.create(Job(scraper=scraper_name, site_id=site_id, mode=config.mode))
            jobs.append(job)
            pending.append((job, site, scraper_name))

    if config.mode == RunMode.sync:
        with ThreadPoolExecutor(max_workers=max_concurrent) as pool:
            for job, site_config, scraper_name in pending:
                pool.submit(_run_job, job, site_config, scraper_name)
    else:
        # Lancement dans un thread dédié qui gère la file avec ThreadPoolExecutor
        def _run_pool():
            with ThreadPoolExecutor(max_workers=max_concurrent) as pool:
                for job, site_config, scraper_name in pending:
                    pool.submit(_run_job, job, site_config, scraper_name)

        threading.Thread(target=_run_pool, daemon=True).start()

    return BatchRunResult(
        total=len(jobs),
        skipped=skipped,
        jobs=[job_store.get(j.job_id) for j in jobs],
    )
