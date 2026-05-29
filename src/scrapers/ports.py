"""
Ports hexagonaux — interfaces partagées entre tous les scrapers.

Définit les contrats d'entrée/sortie indépendamment des adaptateurs
(API, CLI, Airflow...).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, Optional
from uuid import uuid4

from pydantic import BaseModel, Field


class RunMode(str, Enum):
    sync = "sync"
    async_ = "async"


class JobStatus(str, Enum):
    pending = "pending"
    cancelling = "cancelling"
    cancelled = "cancelled"
    running = "running"
    success = "success"
    failed = "failed"


class RunConfig(BaseModel):
    """Paramètres d'entrée pour déclencher un scraper."""
    site_id: str = Field(..., description="Identifiant du site dans config.json (ex: SILFR)")
    mode: RunMode = Field(RunMode.async_, description="sync = bloquant, async = retourne job_id immédiatement")
    config_overrides: Dict[str, Any] = Field(
        default_factory=dict,
        description="Surcharge partielle de la config du site (optionnel)"
    )


class RunResult(BaseModel):
    """Résultat d'exécution d'un scraper."""
    articles_count: int = 0
    cache_dir: str = ""
    details: Dict[str, Any] = Field(default_factory=dict)


class Job(BaseModel):
    """Représentation complète d'un job de scraping."""
    job_id: str = Field(default_factory=lambda: str(uuid4()))
    scraper: str = Field(..., description="Nom du scraper : bing, feed, mastodon")
    site_id: str
    status: JobStatus = JobStatus.pending
    mode: RunMode
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    result: Optional[RunResult] = None
    error: Optional[str] = None
    cancel_requested: bool = False

    def duration_seconds(self) -> Optional[float]:
        if not self.started_at or not self.finished_at:
            return None
        start = datetime.fromisoformat(self.started_at)
        end = datetime.fromisoformat(self.finished_at)
        return (end - start).total_seconds()


class ScraperPort(ABC):
    """Interface que chaque adaptateur de scraper doit implémenter."""

    @abstractmethod
    def run(self, site_config: Dict[str, Any]) -> RunResult:
        """Exécute le scraping pour un site donné et retourne le résultat."""
        ...
