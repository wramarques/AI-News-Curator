"""
Verrou d'exécution — empêche deux jobs identiques (même scraper + même site_id)
de tourner simultanément.

Implémentation DB-backed : l'état de référence est la table `jobs`, pas un set
en mémoire. Cela garantit la cohérence après restart container ou forçage SQL.

Les statuts considérés comme "en cours" : running, cancelling.
"""

from __future__ import annotations

from contextlib import contextmanager


class JobLock:
    """Verrou basé sur la table jobs — pas d'état en mémoire."""

    def is_running(self, scraper: str, site_id: str) -> bool:
        from scrapers.job_store import job_store
        from scrapers.ports import JobStatus
        active = job_store.list_active(scraper=scraper, site_id=site_id)
        return len(active) > 0

    def acquire(self, scraper: str, site_id: str) -> bool:
        """Tente d'acquérir le verrou. Retourne False si déjà en cours."""
        return not self.is_running(scraper, site_id)

    def release(self, scraper: str, site_id: str) -> None:
        """No-op — le verrou est libéré implicitement quand le job change de statut en DB."""
        pass

    @contextmanager
    def lock(self, scraper: str, site_id: str):
        """Context manager — compatible avec l'ancienne interface."""
        acquired = self.acquire(scraper, site_id)
        try:
            yield acquired
        finally:
            pass  # libération implicite via DB


# Singleton partagé par tous les routers
job_lock = JobLock()
