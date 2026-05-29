"""
Modèles SQLAlchemy et engine PostgreSQL.

Tables:
  jobs      — un enregistrement par exécution de scraper
  job_logs  — logs applicatifs rattachés à un job (nettoyage TTL configurable)
"""

from __future__ import annotations

import os
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean, Column, DateTime, ForeignKey, Identity, Integer, String, Text,
    create_engine, text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Session, relationship


# ── Engine ────────────────────────────────────────────────────────────────

def get_postgres_url() -> str:
    url = os.environ.get("POSTGRES_URL")
    if not url:
        raise RuntimeError("Variable d'environnement POSTGRES_URL manquante.")
    return url


def build_engine():
    return create_engine(
        get_postgres_url(),
        pool_pre_ping=True,       # détecte les connexions mortes
        pool_size=5,
        max_overflow=10,
    )


# Lazy singleton — initialisé au premier appel
_engine = None

def get_engine():
    global _engine
    if _engine is None:
        _engine = build_engine()
    return _engine


def get_session() -> Session:
    return Session(get_engine())


# ── Modèles ───────────────────────────────────────────────────────────────

class Base(DeclarativeBase):
    pass


class JobModel(Base):
    __tablename__ = "jobs"

    job_id          = Column(UUID(as_uuid=True), primary_key=True)
    job_number      = Column(Integer, Identity(), unique=True, nullable=False)  # ID lisible
    scraper         = Column(String(50), nullable=False)
    site_id         = Column(String(100), nullable=False)
    status          = Column(String(20), nullable=False, default="pending")
    mode            = Column(String(10), nullable=False)
    created_at      = Column(DateTime(timezone=True), nullable=False)
    started_at      = Column(DateTime(timezone=True), nullable=True)
    finished_at     = Column(DateTime(timezone=True), nullable=True)
    cancel_requested = Column(Boolean, nullable=False, default=False)
    articles_count  = Column(Integer, default=0)
    error           = Column(Text, nullable=True)
    details         = Column(JSONB, nullable=True)

    logs = relationship(
        "JobLogModel",
        back_populates="job",
        cascade="all, delete-orphan",
        order_by="JobLogModel.ts",
    )


class JobLogModel(Base):
    __tablename__ = "job_logs"

    id      = Column(Integer, primary_key=True, autoincrement=True)
    job_id  = Column(UUID(as_uuid=True), ForeignKey("jobs.job_id", ondelete="CASCADE"), nullable=False)
    ts      = Column(DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc))
    level   = Column(String(20), nullable=False, default="INFO")
    message = Column(Text, nullable=False)

    job = relationship("JobModel", back_populates="logs")


# ── Init schema ───────────────────────────────────────────────────────────

def init_db():
    """Crée les tables si elles n'existent pas encore."""
    Base.metadata.create_all(get_engine())

    # Migration idempotente pour bases existantes (anciens schemas).
    with get_engine().connect() as conn:
        conn.execute(text(
            """
            DO $$
            DECLARE
                col_identity text;
            BEGIN
                SELECT is_identity
                INTO col_identity
                FROM information_schema.columns
                WHERE table_schema = 'public'
                  AND table_name = 'jobs'
                  AND column_name = 'job_number';

                IF col_identity = 'NO' THEN
                    IF NOT EXISTS (
                        SELECT 1
                        FROM pg_class
                        WHERE relkind = 'S'
                          AND relname = 'jobs_job_number_seq'
                    ) THEN
                        CREATE SEQUENCE jobs_job_number_seq;
                    END IF;

                    EXECUTE 'ALTER TABLE jobs ALTER COLUMN job_number SET DEFAULT nextval(''jobs_job_number_seq'')';
                    EXECUTE 'ALTER SEQUENCE jobs_job_number_seq OWNED BY jobs.job_number';
                    EXECUTE 'SELECT setval(''jobs_job_number_seq'', COALESCE((SELECT MAX(job_number) FROM jobs), 0), true)';
                END IF;
            END $$;
            """
        ))
        conn.execute(text("UPDATE jobs SET job_number = DEFAULT WHERE job_number IS NULL"))
        conn.execute(text("ALTER TABLE jobs ALTER COLUMN job_number SET NOT NULL"))
        conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS uq_jobs_job_number ON jobs(job_number)"))
        conn.execute(text("ALTER TABLE jobs ADD COLUMN IF NOT EXISTS cancel_requested BOOLEAN NOT NULL DEFAULT FALSE"))

        # Index pour les requêtes fréquentes
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status)"
        ))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS idx_jobs_scraper ON jobs(scraper)"
        ))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS idx_jobs_cancel_requested ON jobs(cancel_requested)"
        ))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS idx_job_logs_job_id ON job_logs(job_id)"
        ))
        conn.execute(text(
            "CREATE INDEX IF NOT EXISTS idx_job_logs_ts ON job_logs(ts)"
        ))
        conn.commit()


# ── Cleanup au démarrage ──────────────────────────────────────────────────

def cleanup_zombie_jobs() -> int:
    """
    Marque comme 'failed' tous les jobs encore en statut 'running' ou 'pending'.

    À appeler au démarrage de l'API : après un restart container, les jobs
    précédents ne reprendront jamais — les laisser 'running' bloquerait
    job_lock et polluerait les dashboards.

    Retourne le nombre de jobs mis à jour.
    """
    with get_session() as session:
        result = session.execute(
            text("""
                UPDATE jobs
                SET status      = 'failed',
                    error       = 'Zombie job — container restarted',
                    finished_at = NOW()
                WHERE status IN ('running', 'pending')
            """)
        )
        count = result.rowcount
        session.commit()
    return count


# ── Nettoyage TTL ─────────────────────────────────────────────────────────

def purge_old_data(
    logs_retention_days: int | None = None,
    jobs_retention_days: int | None = None,
) -> dict:
    """
    Supprime les anciennes données selon les TTL configurés.

    - job_logs : supprimés après LOG_RETENTION_DAYS (défaut 7j)
    - jobs     : supprimés après JOB_RETENTION_DAYS (défaut 30j)
                 uniquement les jobs terminés (success/failed)
    """
    logs_days = logs_retention_days or int(os.environ.get("LOG_RETENTION_DAYS", "7"))
    jobs_days = jobs_retention_days or int(os.environ.get("JOB_RETENTION_DAYS", "30"))

    with get_session() as session:
        logs_deleted = session.execute(text("""
            DELETE FROM job_logs
            WHERE ts < NOW() - INTERVAL ':days days'
        """), {"days": logs_days}).rowcount

        jobs_deleted = session.execute(text("""
            DELETE FROM jobs
                        WHERE status IN ('success', 'failed', 'cancelled')
              AND finished_at < NOW() - INTERVAL ':days days'
        """), {"days": jobs_days}).rowcount

        session.commit()

    return {"logs_deleted": logs_deleted, "jobs_deleted": jobs_deleted}
