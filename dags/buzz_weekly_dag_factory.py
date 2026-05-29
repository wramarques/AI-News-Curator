"""
Buzz Weekly — DAG Factory

Génère dynamiquement un DAG Airflow par site actif dans config.json.

Structure de chaque DAG :
  [feed_scraper] ─┐
  [bing_scraper]  ─┼──► [crew_run]
  [mastodon_scraper] ─┘

Variables d'environnement attendues (injectées par docker-compose) :
  SCRAPERS_API_URL  — ex: http://buzz-crew-scrapers-api:8005
  CREW_API_URL      — ex: http://buzz-crew-main:8006
  CONFIG_PATH_FILE  — ex: /opt/airflow/config/config.json
"""

from __future__ import annotations

import json
import logging
import os
import random
import time
from datetime import timedelta
from pathlib import Path

import pendulum
import requests
from airflow import DAG
from airflow.operators.python import PythonOperator

log = logging.getLogger(__name__)

# ─── Configuration ────────────────────────────────────────────────────────────

SCRAPERS_API_URL = os.getenv("SCRAPERS_API_URL", "http://buzz-crew-scrapers-api:8005")
CREW_API_URL = os.getenv("CREW_API_URL", "http://buzz-crew-main:8006")
CONFIG_PATH = os.getenv("CONFIG_PATH_FILE", "/opt/airflow/config/config.json")

SCRAPER_POLL_INTERVAL = 20                                              # secondes entre deux polls
SCRAPER_POLL_TIMEOUT  = int(os.getenv("SCRAPER_POLL_TIMEOUT",  "14400"))  # 4h max par scraper (preprocessing Ollama CPU)
CREW_POLL_TIMEOUT     = int(os.getenv("CREW_POLL_TIMEOUT",     "10800"))  # 3h max pour le pipeline CrewAI

BASE_SCHEDULE_HOURS = (0, 8, 11, 14, 17, 21)
DAG_TIMEZONE = pendulum.timezone("Europe/Paris")

# ─── Helpers ──────────────────────────────────────────────────────────────────


def _trigger_job(api_base: str, path: str, payload: dict) -> str:
    """Déclenche un job et retourne son job_id.
    Sur 409 (job déjà en cours pour ce scraper/site), attend et retente jusqu'à succès.
    """
    url = f"{api_base}{path}"
    log.info("Déclenchement job — POST %s | payload=%s", url, payload)
    while True:
        resp = requests.post(url, json=payload, timeout=60)
        if resp.status_code == 409:
            log.warning("409 — job déjà en cours pour %s, retry dans %ds", payload, SCRAPER_POLL_INTERVAL)
            time.sleep(SCRAPER_POLL_INTERVAL)
            continue
        resp.raise_for_status()
        job_id = resp.json()["job_id"]
        log.info("Job créé — job_id=%s", job_id)
        return job_id


def _stream_job_logs(job_id: str, since_id: int) -> int:
    """Récupère et affiche les nouveaux logs du job depuis la dernière lecture.
    Retourne le dernier id vu (pour pagination incrémentale).
    """
    try:
        resp = requests.get(
            f"{SCRAPERS_API_URL}/jobs/{job_id}/logs",
            params={"since_id": since_id, "limit": 200},
            timeout=10,
        )
        resp.raise_for_status()
        entries = resp.json()
        for entry in entries:
            level = entry.get("level", "INFO").upper()
            msg = entry.get("message", "")
            ts = entry.get("ts", "")[:19]  # tronque à la seconde
            line = f"[{ts}] {msg}"
            if level == "ERROR":
                log.error(line)
            elif level == "WARNING":
                log.warning(line)
            else:
                log.info(line)
            since_id = max(since_id, entry.get("id", since_id))
    except Exception as e:
        log.debug("Impossible de récupérer les logs du job %s : %s", job_id, e)
    return since_id


def _poll_job(job_id: str, poll_timeout: int) -> None:
    """Attend qu'un job passe en success ou failed, en streamant ses logs internes."""
    deadline = time.time() + poll_timeout
    last_status = None
    since_id = 0

    while time.time() < deadline:
        try:
            resp = requests.get(f"{SCRAPERS_API_URL}/jobs/{job_id}", timeout=30)
            resp.raise_for_status()
            data = resp.json()
            status = data["status"]
            elapsed = int(time.time() - (deadline - poll_timeout))

            if status != last_status:
                log.info(
                    "Job %s (%s/%s) — status=%s | elapsed=%ds",
                    job_id, data.get("scraper"), data.get("site_id"), status, elapsed,
                )
                last_status = status

            # Stream des logs internes à chaque cycle de poll
            since_id = _stream_job_logs(job_id, since_id)

            if status == "success":
                result = data.get("result") or {}
                log.info(
                    "Job %s terminé avec succès — articles=%s | elapsed=%ds",
                    job_id, result.get("articles_count", "?"), elapsed,
                )
                return
            if status == "failed":
                error = data.get("error", "inconnu")
                log.error("Job %s échoué — error=%s", job_id, error)
                raise RuntimeError(
                    f"Job {job_id} ({data.get('scraper')} / {data.get('site_id')}) "
                    f"terminé en échec : {error}"
                )
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
            log.warning("Poll job %s — API injoignable (%s), retry dans %ds", job_id, e, SCRAPER_POLL_INTERVAL)
        time.sleep(SCRAPER_POLL_INTERVAL)
    raise TimeoutError(f"Job {job_id} n'a pas terminé dans les {poll_timeout}s impartis.")


# ─── Callables Airflow ────────────────────────────────────────────────────────


def run_scraper(site_id: str, scraper: str, **_ctx) -> None:
    """Déclenche un scraper et attend sa complétion."""
    log.info("=== Démarrage scraper %s pour site %s ===", scraper, site_id)
    job_id = _trigger_job(
        SCRAPERS_API_URL,
        f"/scrapers/{scraper}/run",
        {"site_id": site_id, "mode": "async"},
    )
    _poll_job(job_id, SCRAPER_POLL_TIMEOUT)
    log.info("=== Scraper %s/%s terminé ===", scraper, site_id)


def run_crew(site_id: str, **_ctx) -> None:
    """Déclenche le pipeline CrewAI et attend sa complétion."""
    log.info("=== Démarrage crew pour site %s ===", site_id)
    job_id = _trigger_job(
        CREW_API_URL,
        "/crew/run",
        {"site_id": site_id, "mode": "async"},
    )
    # Les jobs crew sont dans la même DB → polling via scrapers API
    _poll_job(job_id, CREW_POLL_TIMEOUT)
    log.info("=== Crew %s terminé ===", site_id)


# ─── Factory ──────────────────────────────────────────────────────────────────


def _load_active_sites() -> list[dict]:
    path = Path(CONFIG_PATH)
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        config = json.load(f)
    return [s for s in config.get("sites", []) if s.get("status", True) and "blog_code" in s]


def _get_site_schedule(site_id: str) -> str:
    site_code = site_id.upper()

    if site_code == "IA":
        shift_hours = 0
    elif site_code == "DE":
        shift_hours = 1
    elif site_code == "SEO":
        shift_hours = 2
    else:
        shift_hours = 3

    shifted_hours = sorted({(hour + shift_hours) % 24 for hour in BASE_SCHEDULE_HOURS})
    hours_expr = ",".join(str(hour) for hour in shifted_hours)
    return f"0 {hours_expr} * * 1-5"


def _make_scrap_only_dag(site: dict) -> DAG:
    site_id = site["blog_code"]
    dag_id = f"buzz_{site_id.lower()}_scrap_only"
    schedule = _get_site_schedule(site_id)

    dag = DAG(
        dag_id=dag_id,
        description=f"Scrap-only Buzz Weekly — site {site_id} Scrap Only",
        schedule=schedule,
        start_date=pendulum.datetime(2026, 1, 1, tz=DAG_TIMEZONE),

        catchup=False,
        tags=["buzz", site_id, "scrap-only"],
        default_args={
            "retries": 2,
            "retry_delay": timedelta(seconds=random.randint(300, 600)),  # 5–10 min aléatoire
        },
    )

    with dag:
        scraper_tasks = []

        for scraper in ("feed", "bing", "mastodon"):
            task = PythonOperator(
                task_id=f"{scraper}_scraper",
                python_callable=run_scraper,
                op_kwargs={"site_id": site_id, "scraper": scraper},
            )
            scraper_tasks.append(task)

        # Tous les scrapers en parallèle → crew_run
        scraper_tasks
    return dag

def _make_crew_only_dag(site: dict) -> DAG:
    site_id = site["blog_code"]
    dag_id = f"buzz_{site_id.lower()}_crew_only"

    dag = DAG(
        dag_id=dag_id,
        description=f"Crew-only Buzz Weekly — site {site_id} Crew Only",
        schedule="0 8,14 * * 1-5",
        start_date=pendulum.datetime(2026, 1, 1, tz=DAG_TIMEZONE),

        catchup=False,
        tags=["buzz", site_id, "crew-only"],
        default_args={
            "retries": 0

        },
    )

    with dag:
        PythonOperator(
            task_id="crew_run",
            python_callable=run_crew,
            op_kwargs={"site_id": site_id},
        )

    return dag


def _make_dag(site: dict) -> DAG:
    site_id = site["blog_code"]
    dag_id = f"buzz_{site_id.lower()}"

    dag = DAG(
        dag_id=dag_id,
        description=f"Pipeline ingestion Buzz Weekly — site {site_id}",
        schedule=None,  # déclenché manuellement ou via API Airflow
        start_date=pendulum.datetime(2026, 1, 1, tz=DAG_TIMEZONE),

        catchup=False,
        tags=["buzz", site_id],
        default_args={
            "retries": 0,
        },
    )

    with dag:
        scraper_tasks = []
        for scraper in ("feed", "bing", "mastodon"):
            task = PythonOperator(
                task_id=f"{scraper}_scraper",
                python_callable=run_scraper,
                op_kwargs={"site_id": site_id, "scraper": scraper},
            )
            scraper_tasks.append(task)

        crew_task = PythonOperator(
            task_id="crew_run",
            python_callable=run_crew,
            op_kwargs={"site_id": site_id},
        )

        # Tous les scrapers en parallèle → crew_run
        scraper_tasks >> crew_task

    return dag


# Enregistrement des DAGs dans le namespace global (requis par Airflow)
for _site in _load_active_sites():
    _dag = _make_dag(_site)
    globals()[_dag.dag_id] = _dag

    _dag_crew = _make_crew_only_dag(_site)
    globals()[_dag_crew.dag_id] = _dag_crew

    _dag_scrap = _make_scrap_only_dag(_site)
    globals()[_dag_scrap.dag_id] = _dag_scrap

