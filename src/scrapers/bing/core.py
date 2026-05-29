"""
Adaptateur domaine — Bing scraper.
Wrap run_site() de bing_extractor sans en modifier la logique.
"""

from __future__ import annotations

import glob
import json
import logging
import os
from typing import Any, Dict

from scrapers.ports import RunResult, ScraperPort
from scrapers.path_utils import resolve_env_file_path

log = logging.getLogger(__name__)


class BingScraper(ScraperPort):

    def run(self, site_config: Dict[str, Any]) -> RunResult:
        from bing_extractor import run_site  # import tardif — évite le code module-level au démarrage

        site_id = site_config.get("blog_code", "?")
        cache_news_dir = site_config.get("cache_news_dir", "")

        log.info("[bing] %s — démarrage extraction Bing", site_id)

        # Snapshot avant : fichiers déjà en cache
        before = set(glob.glob(os.path.join(cache_news_dir, "*.json"))) if cache_news_dir else set()

        run_site(site_config)  # retourne None — écrit dans cache_news_dir

        # Différence = articles nouvellement créés
        after = set(glob.glob(os.path.join(cache_news_dir, "*.json"))) if cache_news_dir else set()
        new_files = after - before
        articles_count = len(new_files)

        log.info("[bing] %s — %d nouveaux articles (total en cache: %d)", site_id, articles_count, len(after))

        # Agrégation du volume par requête Bing (source_query dans chaque JSON)
        queries: Dict[str, int] = {}
        for filepath in new_files:
            try:
                with open(filepath, "r", encoding="utf-8") as f:
                    data = json.load(f)
                query = data.get("source_query") or "unknown"
                queries[query] = queries.get(query, 0) + 1
            except Exception:
                pass

        return RunResult(
            articles_count=articles_count,
            cache_dir=site_config.get("cache_dir", ""),
            details={
                "new_files": articles_count,
                "total_cached": len(after),
                "queries": queries,
            },
        )


def load_site_config(site_id: str, overrides: Dict[str, Any] = {}) -> Dict[str, Any]:
    """Charge la config d'un site depuis CONFIG_PATH_FILE et applique les overrides."""
    config_path = resolve_env_file_path(
        "CONFIG_PATH_FILE",
        "src/buzz_weekly_crew/config/config.json",
    )
    with config_path.open("r", encoding="utf-8") as f:
        config = json.load(f)

    sites = {s["blog_code"]: s for s in config.get("sites", []) if "blog_code" in s}
    if site_id not in sites:
        raise ValueError(f"blog_code '{site_id}' introuvable dans {config_path}. Disponibles: {list(sites.keys())}")

    site = {**sites[site_id], **overrides}
    return site
