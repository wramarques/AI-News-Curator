"""
Browser Pool Manager - Gestion thread-safe des instances de navigateur Selenium.

Ce module implémente un pool de navigateurs réutilisables et thread-safe pour éviter :
- Les conflits de sessions entre threads
- La multiplication excessive d'instances Chrome
- Les erreurs "invalid session id"
"""

import os
import threading
import time
import queue
from contextlib import contextmanager
from typing import Optional, Dict, Any
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from buzz_weekly_crew.tools.browser_tools import BrowserTools

# Import du système de logging unifié
try:
    from tools.unified_logging import log_emoji, log_section_start, log_section_end
except ImportError:
    # Fallback si l'import échoue
    def log_emoji(emoji, message):
        print(f"{emoji} {message}")
    def log_section_start(emoji, title, section_id):
        print(f"{emoji} {title}")
    def log_section_end(section_id):
        pass


@dataclass
class BrowserInstance:
    """Représente une instance de navigateur dans le pool."""
    browser_tools: BrowserTools
    thread_id: Optional[int] = None
    created_at: datetime = field(default_factory=datetime.now)
    last_used: datetime = field(default_factory=datetime.now)
    usage_count: int = 0
    is_healthy: bool = True


class BrowserPoolManager:
    """
    Gestionnaire de pool de navigateurs thread-safe.
    
    Fonctionnalités :
    - Pool de navigateurs réutilisables
    - Assignation thread-locale des instances
    - Nettoyage automatique des instances expirées
    - Limitation du nombre maximum d'instances
    """
    
    _instance = None
    _lock = threading.Lock()
    
    def __new__(cls):
        """Singleton thread-safe."""
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
        return cls._instance
    
    def __init__(self):
        if hasattr(self, '_initialized'):
            return
            
        self._initialized = True
        self._pool: Dict[int, BrowserInstance] = {}
        self._pool_lock = threading.RLock()
        self._max_instances = int(os.environ.get("BROWSER_POOL_MAX_INSTANCES", "3"))
        self._instance_timeout = timedelta(minutes=15)  # RÉDUIT : Expiration après 15min
        self._cleanup_thread = None
        self._shutdown = False
        self._semaphore = threading.Semaphore(self._max_instances)  # file d'attente au lieu de raise
        
        # Démarrer le thread de nettoyage
        self._start_cleanup_thread()
    
    def _start_cleanup_thread(self):
        """Démarre le thread de nettoyage automatique."""
        def cleanup_loop():
            while not self._shutdown:
                try:
                    self._cleanup_expired_instances()
                    time.sleep(300)  # Nettoyage toutes les 5 minutes
                except Exception as e:
                    log_emoji("⚠️", f"Erreur dans le cleanup thread: {e}")
        
        self._cleanup_thread = threading.Thread(target=cleanup_loop, daemon=True)
        self._cleanup_thread.start()
    
    def _cleanup_expired_instances(self):
        """Nettoie les instances orphelines ou invalides.

        Règle : si le thread propriétaire est encore actif, on ne touche jamais
        l'instance — même si elle est "vieille" (le thread peut faire des appels
        Ollama longs entre deux usages du browser).
        On n'expire que les instances dont le thread est mort ou la session cassée.
        """
        expired_threads = []

        with self._pool_lock:
            for thread_id, instance in list(self._pool.items()):
                # Thread mort → instance orpheline
                thread_exists = any(t.ident == thread_id for t in threading.enumerate())
                if not thread_exists:
                    expired_threads.append(thread_id)
                    continue

                # Thread vivant mais session cassée → on expire
                if not instance.is_healthy or not instance.browser_tools.is_session_valid():
                    expired_threads.append(thread_id)

                # Thread vivant + session valide → on garde, quelle que soit l'ancienneté
        
        # Nettoyer les instances expirées
        for thread_id in expired_threads:
            self._remove_instance(thread_id)
    
    def _remove_instance(self, thread_id: int):
        """Supprime une instance du pool de manière sécurisée."""
        with self._pool_lock:
            if thread_id in self._pool:
                instance = self._pool.pop(thread_id)
                try:
                    instance.browser_tools.quit()
                    log_emoji("🧹", f"Instance browser supprimée pour thread {thread_id}")
                except Exception as e:
                    log_emoji("⚠️", f"Erreur lors de la fermeture de l'instance {thread_id}: {e}")
    
    def _create_new_instance(self, site_config: Dict[str, Any] = None) -> BrowserInstance:
        """Crée une nouvelle instance de navigateur."""
        try:
            browser_tools = BrowserTools(site=site_config, headless=True)
            instance = BrowserInstance(
                browser_tools=browser_tools,
                thread_id=threading.current_thread().ident
            )
            log_emoji("🆕", f"Nouvelle instance browser créée pour thread {instance.thread_id}")
            return instance
        except Exception as e:
            log_emoji("❌", f"Erreur lors de la création d'instance browser: {e}")
            raise
    
    @contextmanager
    def get_browser(self, site_config: Dict[str, Any] = None):
        """
        Context manager pour obtenir une instance de navigateur thread-safe.
        
        Usage:
        with browser_pool.get_browser(site_config) as browser:
            content = browser.get_content_from_url_selenium(url)
        """
        current_thread_id = threading.current_thread().ident
        instance = None
        acquired = False

        # Attendre un slot disponible — timeout configurable via BROWSER_POOL_SLOT_TIMEOUT (défaut 60min)
        slot_timeout = int(os.environ.get("BROWSER_POOL_SLOT_TIMEOUT", "3600"))
        log_emoji("⏳", f"Tentative pour {current_thread_id} d'acquisition d'un slot browser...")

        acquired = self._semaphore.acquire(timeout=0)  # essai non-bloquant
        if not acquired:
            log_emoji("⏳", f"Thread {current_thread_id} en attente d'un slot browser (timeout={slot_timeout}s)...")
            acquired = self._semaphore.acquire(timeout=slot_timeout)
        if not acquired:
            raise RuntimeError(f"Timeout ({slot_timeout}s) en attente d'un slot browser — tous les {self._max_instances} slots occupés")

        try:
            with self._pool_lock:
                instance = self._create_new_instance(site_config)
                self._pool[current_thread_id] = instance
                instance.last_used = datetime.now()
                instance.usage_count += 1

            yield instance.browser_tools

        except Exception as e:
            if instance:
                instance.is_healthy = False
            print(f"[❌] Erreur dans get_browser pour thread {current_thread_id}: {e}")
            raise

        finally:
            if instance:
                instance.last_used = datetime.now()
                self._remove_instance(current_thread_id)
            if acquired:
                self._semaphore.release()
    
    def get_pool_status(self) -> Dict[str, Any]:
        """Retourne l'état actuel du pool."""
        with self._pool_lock:
            return {
                'total_instances': len(self._pool),
                'max_instances': self._max_instances,
                'instances': {
                    thread_id: {
                        'created_at': instance.created_at.isoformat(),
                        'last_used': instance.last_used.isoformat(),
                        'usage_count': instance.usage_count,
                        'is_healthy': instance.is_healthy
                    }
                    for thread_id, instance in self._pool.items()
                }
            }
    
    def get_pool_status(self):
        """Retourne le status détaillé du pool pour diagnostic."""
        with self._pool_lock:
            status = {
                'active_instances': len(self._pool),
                'max_instances': self._max_instances,
                'instances': {}
            }
            
            for thread_id, instance in self._pool.items():
                status['instances'][thread_id] = {
                    'usage_count': instance.usage_count,
                    'created_at': instance.created_at.isoformat(),
                    'last_used': instance.last_used.isoformat(),
                    'is_healthy': instance.is_healthy,
                    'age_minutes': (datetime.now() - instance.created_at).total_seconds() / 60
                }
            
            return status
    
    def log_pool_status(self):
        """Log le status du pool avec le système unifié."""
        status = self.get_pool_status()
        log_emoji("📊", f"Pool Browser: {status['active_instances']}/{status['max_instances']} instances actives")
        
        for thread_id, info in status['instances'].items():
            log_emoji("🔧", f"Thread {thread_id}: {info['usage_count']} utilisations, âge {info['age_minutes']:.1f}min")
    
    def shutdown(self):
        """Ferme tous les navigateurs et arrête le gestionnaire."""
        log_emoji("🛑", "Arrêt du BrowserPoolManager...")
        self._shutdown = True
        
        with self._pool_lock:
            for thread_id in list(self._pool.keys()):
                self._remove_instance(thread_id)
        
        if self._cleanup_thread and self._cleanup_thread.is_alive():
            self._cleanup_thread.join(timeout=5)
        
        log_emoji("✅", "BrowserPoolManager arrêté")


# Instance globale du gestionnaire de pool
browser_pool = BrowserPoolManager()


@contextmanager
def get_browser_instance(site_config: Dict[str, Any] = None):
    """
    Helper function pour obtenir facilement une instance de navigateur.
    
    Usage:
    from buzz_weekly_crew.tools.browser_pool import get_browser_instance
    
    with get_browser_instance({'blog_code': 'TEST'}) as browser:
        content = browser.get_content_from_url_selenium(url)
    """
    with browser_pool.get_browser(site_config) as browser:
        yield browser


def print_pool_status():
    """Affiche l'état du pool de navigateurs."""
    status = browser_pool.get_pool_status()
    print(f"[📊] Pool Status: {status['total_instances']}/{status['max_instances']} instances")
    for thread_id, info in status['instances'].items():
        print(f"  Thread {thread_id}: {info['usage_count']} utilisations, "
              f"dernière utilisation: {info['last_used']}")