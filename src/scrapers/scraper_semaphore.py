"""
Semaphore global — limite le nombre de scrapers browser actifs simultanément.

Partagé par tous les routers (bing, feed, mastodon).
La limite est calée sur BROWSER_POOL_MAX_INSTANCES pour éviter la saturation
du pool Chrome.
"""

from __future__ import annotations

import os
import threading

_max = int(os.environ.get("BROWSER_POOL_MAX_INSTANCES", "3"))
scraper_semaphore = threading.Semaphore(_max)
