"""
JobStore — backend PostgreSQL.

Interface identique à l'ancienne version in-memory :
les routers et api.py n'ont pas besoin de changer.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import List, Optional
from uuid import UUID

from scrapers.db import JobLogModel, JobModel, get_session, purge_old_data
from scrapers.ports import Job, JobStatus, RunResult


def _model_to_job(m: JobModel) -> Job:
    return Job(
        job_id=str(m.job_id),
        scraper=m.scraper,
        site_id=m.site_id,
        status=JobStatus(m.status),
        mode=m.mode,
        created_at=m.created_at.isoformat(),
        started_at=m.started_at.isoformat() if m.started_at else None,
        finished_at=m.finished_at.isoformat() if m.finished_at else None,
        result=RunResult(**m.details) if m.details else None,
        error=m.error,
        cancel_requested=bool(m.cancel_requested),
    )


class JobStore:

    def create(self, job: Job) -> Job:
        with get_session() as session:
            m = JobModel(
                job_id=UUID(job.job_id),
                scraper=job.scraper,
                site_id=job.site_id,
                status=job.status.value,
                mode=job.mode.value,
                created_at=datetime.fromisoformat(job.created_at),
                cancel_requested=job.cancel_requested,
            )
            session.add(m)
            session.commit()
            session.refresh(m)
        return job

    def get(self, job_id: str) -> Optional[Job]:
        with get_session() as session:
            m = session.get(JobModel, UUID(job_id))
            return _model_to_job(m) if m else None

    def update(self, job: Job) -> Job:
        with get_session() as session:
            m = session.get(JobModel, UUID(job.job_id))
            if not m:
                return job
            m.status = job.status.value
            m.started_at = datetime.fromisoformat(job.started_at) if job.started_at else None
            m.finished_at = datetime.fromisoformat(job.finished_at) if job.finished_at else None
            m.articles_count = job.result.articles_count if job.result else 0
            m.error = job.error
            m.details = job.result.model_dump() if job.result else None
            m.cancel_requested = job.cancel_requested
            session.commit()
        return job

    def request_cancel(self, job_id: str) -> Optional[Job]:
        try:
            uid = UUID(job_id)
        except ValueError:
            return None

        with get_session() as session:
            m = session.get(JobModel, uid)
            if not m:
                return None

            if m.status in (JobStatus.pending.value, JobStatus.running.value):
                m.cancel_requested = True
                if m.status == JobStatus.pending.value:
                    m.status = JobStatus.cancelled.value
                    m.finished_at = datetime.now(timezone.utc)
                    m.error = "Annulé par l'utilisateur avant démarrage"
                else:
                    m.status = JobStatus.cancelling.value
                session.commit()
                session.refresh(m)
                return _model_to_job(m)

            return _model_to_job(m)

    def is_cancel_requested(self, job_id: str) -> bool:
        try:
            uid = UUID(job_id)
        except ValueError:
            return False

        with get_session() as session:
            m = session.get(JobModel, uid)
            return bool(m and m.cancel_requested)

    def list_active(self, scraper: str, site_id: str) -> List[Job]:
        """Retourne les jobs actifs (running/cancelling) pour un scraper+site_id donné.
        Utilisé par job_lock pour vérifier si un verrou est pris — source de vérité DB.
        """
        from scrapers.db import JobModel
        with get_session() as session:
            rows = (
                session.query(JobModel)
                .filter(
                    JobModel.scraper == scraper,
                    JobModel.site_id == site_id,
                    JobModel.status.in_(["running", "cancelling"]),
                )
                .all()
            )
            return [_model_to_job(r) for r in rows]

    def list(
        self,
        scraper: Optional[str] = None,
        status: Optional[JobStatus] = None,
    ) -> List[Job]:
        with get_session() as session:
            q = session.query(JobModel)
            if scraper:
                q = q.filter(JobModel.scraper == scraper)
            if status:
                q = q.filter(JobModel.status == status.value)
            rows = q.order_by(JobModel.created_at.desc()).all()
            return [_model_to_job(r) for r in rows]

    def get_logs(self, job_id: str, limit: int = 500) -> List[dict]:
        with get_session() as session:
            rows = (
                session.query(JobLogModel)
                .filter(JobLogModel.job_id == UUID(job_id))
                .order_by(JobLogModel.ts)
                .limit(limit)
                .all()
            )
            return [
                {"ts": r.ts.isoformat(), "level": r.level, "message": r.message}
                for r in rows
            ]

    def purge_expired(
        self,
        logs_retention_days: int | None = None,
        jobs_retention_days: int | None = None,
    ) -> dict:
        return purge_old_data(logs_retention_days, jobs_retention_days)


# Instance partagée
job_store = JobStore()
