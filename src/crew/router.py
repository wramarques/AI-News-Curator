"""
Crew router — déclenche le pipeline CrewAI complet.

Routes:
  POST /crew/run      → kickoff BuzzWeeklyCrew pour un site (sync ou async)
  POST /crew/run-all  → kickoff BuzzWeeklyCrew pour tous les sites actifs (async uniquement)
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import List

from fastapi import APIRouter, HTTPException

from scrapers.feed.core import load_site_config
from scrapers.job_store import job_store
from scrapers.path_utils import resolve_env_file_path
from scrapers.pg_log_handler import clear_job_context, set_job_context
from scrapers.ports import Job, JobStatus, RunConfig, RunMode, RunResult

router = APIRouter(prefix="/crew", tags=["crew"])


def _run_job(job: Job, site_config: dict) -> None:
    set_job_context(job.job_id)
    if job_store.is_cancel_requested(job.job_id):
        job.status = JobStatus.cancelled
        job.error = "Annulé par l'utilisateur"
        job.finished_at = datetime.now(timezone.utc).isoformat()
        job_store.update(job)
        clear_job_context()
        return

    job.status = JobStatus.running
    job.started_at = datetime.now(timezone.utc).isoformat()
    job_store.update(job)

    try:
        # patch_litellm doit être importé avant tout appel LiteLLM
        import buzz_weekly_crew.tools.patch_litellm  # noqa: F401
        from buzz_weekly_crew.crew import BuzzWeeklyCrew
        from buzz_weekly_crew.tools.tools_project import find_project_root

        # Résolution des chemins relatifs → absolus (même logique que main.py)
        project_root = find_project_root()
        for key in ("cache_dir", "cache_generated_dir", "cache_classifier_dir"):
            value = site_config.get(key, "")
            if value and not Path(value).is_absolute():
                site_config[key] = str(project_root / value)

        BuzzWeeklyCrew(
            MODEL=os.getenv("MODEL"),
            API_BASE=os.getenv("API_BASE"),
            SITE=site_config,
        ).crew().kickoff(inputs=site_config)

        # Compte les articles sélectionnés depuis le fichier de sortie
        articles_count = 0
        generated_dir = site_config.get("cache_generated_dir", "")
        if generated_dir:
            result_file = Path(generated_dir) / "5_selected_articles.json"
            if result_file.exists():
                try:
                    data = json.loads(result_file.read_text(encoding="utf-8"))
                    if isinstance(data, list):
                        articles_count = len(data)
                    elif isinstance(data, dict):
                        articles_count = len(data.get("sources", []))
                except Exception:
                    pass

        if job_store.is_cancel_requested(job.job_id):
            job.status = JobStatus.cancelled
            job.error = "Annulé par l'utilisateur"
        else:
            job.status = JobStatus.success
            job.result = RunResult(
                articles_count=articles_count,
                cache_dir=generated_dir,
            )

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


@router.post("/run", response_model=Job, summary="Déclencher le pipeline CrewAI complet")
def run_crew(config: RunConfig):
    try:
        site_config = load_site_config(config.site_id, config.config_overrides)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Erreur chargement config: {e}")

    if not site_config.get("status", True):
        raise HTTPException(
            status_code=422,
            detail=f"Site '{config.site_id}' est désactivé dans la config.",
        )

    job = job_store.create(Job(scraper="crew", site_id=config.site_id, mode=config.mode))

    if config.mode == RunMode.sync:
        _run_job(job, site_config)
    else:
        threading.Thread(target=_run_job, args=(job, site_config), daemon=True).start()

    return job_store.get(job.job_id)


@router.post("/run-all", response_model=List[Job], summary="Déclencher le pipeline CrewAI pour tous les sites actifs")
def run_crew_all(config_overrides: dict = {}):
    """Lance le pipeline CrewAI en parallèle pour tous les sites actifs (status=true) du config.json."""
    config_path = resolve_env_file_path(
        "CONFIG_PATH_FILE",
        "src/buzz_weekly_crew/config/config.json",
    )
    with config_path.open("r", encoding="utf-8") as f:
        config = json.load(f)

    sites = [s for s in config.get("sites", []) if s.get("status", True) and "blog_code" in s]
    if not sites:
        raise HTTPException(status_code=404, detail="Aucun site actif trouvé dans config.json")

    jobs = []
    for site in sites:
        site_config = {**site, **config_overrides}
        job = job_store.create(Job(scraper="crew", site_id=site["blog_code"], mode=RunMode.async_))
        threading.Thread(target=_run_job, args=(job, site_config), daemon=True).start()
        jobs.append(job_store.get(job.job_id))

    return jobs
