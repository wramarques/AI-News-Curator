"""
Scrapers API — point d'entrée FastAPI.

Routes:
  POST /scrapers/bing/run       → déclencher scraping Bing
  POST /scrapers/feed/run       → déclencher scraping Feed RSS
  POST /scrapers/mastodon/run   → déclencher scraping Mastodon
  GET  /jobs                    → lister les jobs
  GET  /jobs/{job_id}           → statut d'un job (polling Airflow)
  GET  /jobs/{job_id}/logs      → logs internes d'un job (depuis job_logs)
    POST /jobs/{job_id}/cancel    → demander l'annulation d'un job en cours
  DELETE /jobs/purge            → nettoyer les jobs expirés
  GET  /                        → health check
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query
from typing import List, Optional

from scrapers.db import cleanup_zombie_jobs, init_db
from scrapers.ports import Job, JobStatus
from scrapers.pg_log_handler import register_pg_handler
from scrapers.job_store import job_store
from scrapers.bing.router import router as bing_router
from scrapers.feed.router import router as feed_router
from scrapers.mastodon.router import router as mastodon_router
from scrapers.batch.router import router as batch_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Assure la creation du schema SQL (idempotent) meme avec un volume Postgres existant.
    init_db()
    # Nettoie les zombie jobs laissés par un restart container précédent.
    cleanup_zombie_jobs()
    # Branche le handler de logs PostgreSQL pour persister les logs par job.
    register_pg_handler()
    yield


app = FastAPI(
    title="Buzz Weekly Crew — Scrapers API",
    version="1.0.0",
    description="Pilotage des scrapers via API (Airflow ou CLI). Supporte les modes sync et async.",
    lifespan=lifespan,
)

app.include_router(bing_router)
app.include_router(feed_router)
app.include_router(mastodon_router)
app.include_router(batch_router)


# ── Health ────────────────────────────────────

@app.get("/", tags=["health"])
def root():
    jobs = job_store.list()
    by_status = {s.value: 0 for s in JobStatus}
    for j in jobs:
        by_status[j.status.value] += 1
    return {
        "service": "buzz-crew-scrapers-api",
        "total_jobs": len(jobs),
        "jobs_by_status": by_status,
    }


# ── Jobs ─────────────────────────────────────

@app.get("/jobs", response_model=List[Job], tags=["jobs"])
def list_jobs(
    scraper: Optional[str] = Query(None, description="Filtrer par scraper : bing, feed, mastodon"),
    status: Optional[JobStatus] = Query(None, description="Filtrer par statut"),
):
    return job_store.list(scraper=scraper, status=status)


@app.get("/jobs/{job_id}", response_model=Job, tags=["jobs"])
def get_job(job_id: str):
    job = job_store.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' introuvable")
    return job


@app.post("/jobs/{job_id}/cancel", response_model=Job, tags=["jobs"])
def cancel_job(job_id: str):
    """Demande l'annulation d'un job en cours (pending/running)."""
    from uuid import UUID

    try:
        UUID(job_id)
    except ValueError:
        raise HTTPException(status_code=422, detail=f"job_id invalide : {job_id}")

    job = job_store.request_cancel(job_id)
    if not job:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' introuvable")
    return job


@app.get("/jobs/{job_id}/logs", tags=["jobs"])
def get_job_logs(
    job_id: str,
    since_id: int = Query(0, description="Retourner uniquement les entrées avec id > since_id (pagination)"),
    limit: int = Query(200, description="Nombre max de lignes retournées"),
):
    """Retourne les logs internes d'un job depuis la table job_logs."""
    from scrapers.db import get_session, JobLogModel
    from uuid import UUID

    try:
        uid = UUID(job_id)
    except ValueError:
        raise HTTPException(status_code=422, detail=f"job_id invalide : {job_id}")

    with get_session() as session:
        rows = (
            session.query(JobLogModel)
            .filter(JobLogModel.job_id == uid, JobLogModel.id > since_id)
            .order_by(JobLogModel.ts)
            .limit(limit)
            .all()
        )
    return [
        {"id": r.id, "ts": r.ts.isoformat(), "level": r.level, "message": r.message}
        for r in rows
    ]


@app.delete("/jobs/purge", tags=["jobs"])
def purge_jobs():
    """Supprime les jobs terminés depuis plus de 24h."""
    count = job_store.purge_expired()
    return {"purged": count}
