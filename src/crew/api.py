"""
Buzz Weekly Crew — Main API

Point d'entrée FastAPI pour déclencher le pipeline CrewAI complet.
Airflow appelle POST /crew/run ; les jobs sont tracés dans PostgreSQL
(base partagée avec buzz-crew-scrapers-api).

Routes:
  POST /crew/run        → déclencher le pipeline CrewAI
  GET  /jobs            → lister les jobs (via scrapers.api)
  GET  /jobs/{job_id}   → statut d'un job   (via scrapers.api)
  GET  /                → health check
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI

from scrapers.db import cleanup_zombie_jobs, init_db
from scrapers.pg_log_handler import register_pg_handler
from scrapers.job_store import job_store
from scrapers.ports import JobStatus
from crew.router import router as crew_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    cleanup_zombie_jobs()
    register_pg_handler()
    yield


app = FastAPI(
    title="Buzz Weekly Crew — Main API",
    version="1.0.0",
    description="Déclenchement du pipeline CrewAI complet via HTTP. Conçu pour être piloté par Airflow.",
    lifespan=lifespan,
)

app.include_router(crew_router)


@app.get("/", tags=["health"])
def root():
    jobs = job_store.list(scraper="crew")
    by_status = {s.value: 0 for s in JobStatus}
    for j in jobs:
        by_status[j.status.value] += 1
    return {
        "service": "buzz-crew-main",
        "total_crew_jobs": len(jobs),
        "jobs_by_status": by_status,
    }
