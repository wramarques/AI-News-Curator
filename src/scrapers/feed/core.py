"""
Adaptateur domaine — Feed scraper.
Wrap run_site() de feed_extractor sans en modifier la logique.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict

from scrapers.ports import RunResult, ScraperPort
from scrapers.path_utils import resolve_env_file_path

log = logging.getLogger(__name__)


class FeedScraper(ScraperPort):

    def run(self, site_config: Dict[str, Any]) -> RunResult:
        from feed_extractor import run_site  # import tardif

        site_id = site_config.get("blog_code", "?")
        log.info("[feed] %s — démarrage extraction RSS", site_id)

        result_json = run_site(site_config)

        articles_count = 0
        if result_json:
            try:
                data = json.loads(result_json)
                articles_count = len(data.get("sources", []))
            except (json.JSONDecodeError, TypeError):
                pass

        log.info("[feed] %s — %d articles extraits", site_id, articles_count)

        return RunResult(
            articles_count=articles_count,
            cache_dir=site_config.get("cache_dir", ""),
            details={"sources_extracted": articles_count},
        )


def load_site_config(site_id: str, overrides: Dict[str, Any] = {}) -> Dict[str, Any]:
    config_path = resolve_env_file_path(
        "CONFIG_PATH_FILE",
        "src/buzz_weekly_crew/config/config.json",
    )
    with config_path.open("r", encoding="utf-8") as f:
        config = json.load(f)

    sites = {s["blog_code"]: s for s in config.get("sites", []) if "blog_code" in s}
    if site_id not in sites:
        raise ValueError(f"blog_code '{site_id}' introuvable dans {config_path}. Disponibles: {list(sites.keys())}")

    return {**sites[site_id], **overrides}
