"""
Handler logging Python qui capture les logs par job via thread-local.

Usage dans les routers :
    from scrapers.pg_log_handler import set_job_context, clear_job_context
    set_job_context(job_id)
    run_site(...)
    clear_job_context()

Tous les appels log_emoji() / logging dans le même thread seront
automatiquement associés au job_id courant et persistés en base.
"""

from __future__ import annotations

import logging
import os
import threading
from datetime import datetime, timezone
from uuid import UUID

_local = threading.local()


def set_job_context(job_id: str) -> None:
    _local.job_id = job_id


def clear_job_context() -> None:
    _local.job_id = None


def get_current_job_id() -> str | None:
    return getattr(_local, "job_id", None)


class PgJobLogHandler(logging.Handler):
    """
    Handler logging qui écrit dans job_logs pour le job du thread courant.
    Ignoré silencieusement si aucun job_id n'est défini dans le thread.
    """

    def emit(self, record: logging.LogRecord) -> None:
        job_id = get_current_job_id()
        if not job_id:
            return

        try:
            from scrapers.db import get_session, JobLogModel

            log = JobLogModel(
                job_id=UUID(job_id),
                ts=datetime.now(timezone.utc),
                level=record.levelname,
                message=self.format(record),
            )
            with get_session() as session:
                session.add(log)
                session.commit()
        except Exception:
            # Ne jamais crasher l'extracteur à cause du logging
            pass


# ── Enregistrement du handler sur le logger buzz_weekly_crew ─────────────

_handler_registered = False


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _env_log_level(name: str, fallback: str) -> int:
    level_name = os.getenv(name, fallback).upper()
    return getattr(logging, level_name, logging.INFO)


def register_pg_handler() -> None:
    """
    À appeler une fois au démarrage de l'API.
    Attache le handler au logger 'buzz_weekly_crew' pour capturer
    tous les log_emoji() émis par les extracteurs.
    """
    global _handler_registered
    if _handler_registered:
        return

    if not _env_bool("SCRAPERS_DB_LOG_ENABLED", True):
        return

    base_log_level = os.getenv("LOG_LEVEL", "INFO")
    app_logger_level = _env_log_level("SCRAPERS_APP_LOG_LEVEL", base_log_level)
    db_handler_level = _env_log_level("SCRAPERS_DB_LOG_HANDLER_LEVEL", base_log_level)

    handler = PgJobLogHandler()
    handler.setLevel(db_handler_level)
    handler.setFormatter(logging.Formatter("%(message)s"))

    # Niveau pilotable par env pour capter INFO/WARNING/... selon besoin.
    extractors_logger = logging.getLogger("buzz_weekly_crew")
    unified_logger = logging.getLogger("buzz_weekly_crew_unified")

    extractors_logger.setLevel(app_logger_level)
    unified_logger.setLevel(app_logger_level)

    # Logger racine des extracteurs
    extractors_logger.addHandler(handler)
    # Logger centralisé de unified_logging
    unified_logger.addHandler(handler)

    _handler_registered = True
