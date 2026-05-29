from datetime import datetime, timezone
import threading

from fastapi import APIRouter, HTTPException

from scrapers.mastodon.core import MastodonScraper, load_site_config
from scrapers.job_lock import job_lock
from scrapers.job_store import job_store
from scrapers.pg_log_handler import clear_job_context, set_job_context
from scrapers.ports import Job, JobStatus, RunConfig, RunMode
from scrapers.scraper_semaphore import scraper_semaphore

router = APIRouter(prefix="/scrapers/mastodon", tags=["mastodon"])
_scraper = MastodonScraper()


def _run_job(job: Job, site_config: dict):
    scraper_semaphore.acquire()
    set_job_context(job.job_id)
    if job_store.is_cancel_requested(job.job_id):
        job.status = JobStatus.cancelled
        job.error = "Annulé par l'utilisateur"
        job.finished_at = datetime.now(timezone.utc).isoformat()
        job_store.update(job)
        clear_job_context()
        job_lock.release("mastodon", job.site_id)
        scraper_semaphore.release()
        return

    job.status = JobStatus.running
    job.started_at = datetime.now(timezone.utc).isoformat()
    job_store.update(job)
    try:
        result = _scraper.run(site_config)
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
        job_lock.release("mastodon", job.site_id)
        scraper_semaphore.release()


@router.post("/run", response_model=Job, summary="Déclencher le scraping Mastodon")
def run_mastodon(config: RunConfig):
    if not job_lock.acquire("mastodon", config.site_id):
        raise HTTPException(status_code=409, detail=f"Un job mastodon est déjà en cours pour '{config.site_id}'")

    try:
        site_config = load_site_config(config.site_id, config.config_overrides)
    except ValueError as e:
        job_lock.release("mastodon", config.site_id)
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        job_lock.release("mastodon", config.site_id)
        raise HTTPException(status_code=500, detail=f"Erreur chargement config: {e}")

    job = job_store.create(Job(scraper="mastodon", site_id=config.site_id, mode=config.mode))

    if config.mode == RunMode.sync:
        _run_job(job, site_config)
    else:
        threading.Thread(target=_run_job, args=(job, site_config), daemon=True).start()

    return job_store.get(job.job_id)
