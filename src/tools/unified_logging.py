import sys
import os
src_path = os.path.dirname(os.path.abspath(__file__))
src_dir = os.path.dirname(src_path)
if src_dir not in sys.path:
    sys.path.insert(0, src_dir)
try:
    from log_server import emit_app_log, emit_thread_log
except ImportError:
    try:
        import sys
        main_mod = sys.modules.get('log_server', sys.modules.get('__main__'))
        emit_app_log = getattr(main_mod, 'emit_app_log', None)
        emit_thread_log = getattr(main_mod, 'emit_thread_log', None)
    except Exception:
        emit_app_log = None
        emit_thread_log = None

import asyncio
"""
Module de logging unifié pour buzz_weekly_crew - Version Centralisée
====================================================================

Ce module fournit une configuration centralisée du logging avec:
- Logging unifié dans un seul fichier avec contexte
- Indentation pour la lisibilité
- Rotation automatique des fichiers  
- Niveaux paramétrables
- Configuration via variables d'environnement
- Formatage avec source et méthode
"""

import os
import logging
import logging.handlers
from pathlib import Path
from typing import Optional, Dict
from datetime import datetime, timedelta
import inspect
import threading


class UnifiedLogger:
    """Gestionnaire de logging unifié centralisé avec indentation et contexte."""
    
    _loggers = {}  # Cache des loggers créés
    _configured = False
    _main_logger = None  # Logger principal centralisé
    _indent_level: Dict[str, int] = {}  # Niveau d'indentation par thread/module
    
    @classmethod
    def configure_logging(cls) -> None:
        """Configuration globale du logging centralisé."""
        if cls._configured:
            return
            
        # Lecture de la configuration depuis .env
        log_level = os.getenv('LOG_LEVEL', 'INFO').upper()
        log_console_enabled = os.getenv('LOG_CONSOLE_ENABLED', 'true').lower() == 'true'
        log_file_enabled = os.getenv('LOG_FILE_ENABLED', 'true').lower() == 'true'
        log_dir = Path(os.getenv('LOG_DIR', './logs'))
        log_max_size_mb = int(os.getenv('LOG_MAX_SIZE_MB', '10'))
        log_backup_count = int(os.getenv('LOG_BACKUP_COUNT', '5'))
        
        # Créer le répertoire de logs
        log_dir.mkdir(exist_ok=True)
        
        # Configuration du niveau global
        numeric_level = getattr(logging, log_level, logging.INFO)
        
        # Créer le logger principal centralisé
        cls._main_logger = logging.getLogger('buzz_weekly_crew')
        cls._main_logger.setLevel(numeric_level)
        
        # Format centralisé avec contexte
        formatter = logging.Formatter(
            fmt='%(asctime)s - %(levelname)s - %(message)s',
            datefmt='%Y-%m-%d %H:%M:%S'
        )
        
        # Handler console si activé
        if log_console_enabled:
            console_handler = logging.StreamHandler()
            console_handler.setFormatter(formatter)
            cls._main_logger.addHandler(console_handler)
        
        # Handler fichier centralisé si activé
        if log_file_enabled:
            log_file = log_dir / 'buzz_weekly_crew_unified.log'
            file_handler = logging.handlers.RotatingFileHandler(
                log_file,
                maxBytes=log_max_size_mb * 1024 * 1024,
                backupCount=log_backup_count,
                encoding='utf-8'
            )
            file_handler.setFormatter(formatter)
            cls._main_logger.addHandler(file_handler)
        
        # Stocker la configuration
        cls._config = {
            'level': numeric_level,
            'console_enabled': log_console_enabled,
            'file_enabled': log_file_enabled,
            'log_dir': log_dir,
            'formatter': formatter,
            'max_size_mb': log_max_size_mb,
            'backup_count': log_backup_count
        }
        
        cls._configured = True
        
    @classmethod
    def get_logger(cls, name: str, module_enabled_key: Optional[str] = None) -> logging.Logger:
        """
        Obtenir un logger unifié avec configuration automatique.
        
        Args:
            name: Nom du logger (généralement le nom du module)
            module_enabled_key: Clé .env pour activer/désactiver ce module (ex: 'LOG_PREPROCESSING_ENABLED')
        
        Returns:
            Logger configuré
        """
        if name in cls._loggers:
            return cls._loggers[name]
            
        # S'assurer que la configuration est faite
        cls.configure_logging()
        
        # Vérifier si ce module spécifique est activé
        if module_enabled_key:
            module_enabled = os.getenv(module_enabled_key, 'true').lower() == 'true'
            if not module_enabled:
                # Retourner un logger désactivé
                null_logger = logging.getLogger(f'{name}_disabled')
                null_logger.addHandler(logging.NullHandler())
                null_logger.setLevel(logging.CRITICAL + 1)  # Désactiver tous les messages
                cls._loggers[name] = null_logger
                return null_logger
        
        # Créer le logger
        logger = logging.getLogger(name)
        logger.setLevel(cls._config['level'])
        
        # Éviter la duplication des handlers
        if logger.handlers:
            logger.handlers.clear()
        
        # Handler console
        if cls._config['console_enabled']:
            console_handler = logging.StreamHandler()
            console_handler.setLevel(cls._config['level'])
            console_handler.setFormatter(cls._config['formatter'])
            logger.addHandler(console_handler)
        
        # Handler fichier avec rotation
        if cls._config['file_enabled']:
            log_file = cls._config['log_dir'] / f'{name.replace(".", "_")}.log'
            file_handler = logging.handlers.RotatingFileHandler(
                filename=log_file,
                maxBytes=cls._config['max_size_mb'] * 1024 * 1024,
                backupCount=cls._config['backup_count'],
                encoding='utf-8'
            )
            file_handler.setLevel(cls._config['level'])
            file_handler.setFormatter(cls._config['formatter'])
            logger.addHandler(file_handler)
        
        # Éviter la propagation vers le logger root
        logger.propagate = False
        
        # Sauvegarder dans le cache
        cls._loggers[name] = logger
        
        return logger
    
    @classmethod
    def _get_context_info(cls) -> tuple:
        """Récupérer les informations de contexte (fichier, fonction)."""
        frame = inspect.currentframe()
        try:
            # Remonter la pile d'appels pour trouver l'appelant réel
            for _ in range(5):  # Remonte de plusieurs niveaux
                frame = frame.f_back
                if frame is None:
                    break
                    
                filename = os.path.basename(frame.f_code.co_filename)
                function_name = frame.f_code.co_name
                
                # Ignorer les fichiers internes du système de logging
                if filename != 'unified_logging.py' and not filename.startswith('logging'):
                    return filename, function_name
                    
            return "unknown.py", "unknown_function"
        finally:
            del frame
    
    @classmethod
    def _get_indent_key(cls) -> str:
        """Générer une clé unique pour l'indentation basée sur le thread et le contexte."""
        thread_id = threading.current_thread().ident
        filename, function_name = cls._get_context_info()
        return f"{thread_id}_{filename}_{function_name}"
    
    @classmethod
    def log_centralized(cls, emoji: str, message: str, source_module: str, level: str = "info", indent_change: int = 0) -> None:
        """
        Log centralisé avec contexte et indentation.
        
        Args:
            emoji: Emoji à afficher
            message: Message à logger
            source_module: Module source (ex: 'bing_extractor', 'preprocessing')
            level: Niveau de log ('debug', 'info', 'warning', 'error', 'critical')
            indent_change: Changement d'indentation (+1 pour entrer, -1 pour sortir, 0 pour maintenir)
        """
        cls.configure_logging()
        
        if cls._main_logger is None:
            return
            
        # Gestion de l'indentation
        indent_key = cls._get_indent_key()
        current_indent = cls._indent_level.get(indent_key, 0)
        
        if indent_change != 0:
            current_indent = max(0, current_indent + indent_change)
            cls._indent_level[indent_key] = current_indent
        
        # Récupérer le contexte
        filename, function_name = cls._get_context_info()
        
        # Créer l'indentation
        indent = "  " * current_indent
        
        # Format du message avec contexte
        context_info = f"[{filename}:{function_name}]" if function_name != "unknown_function" else f"[{filename}]"
        formatted_message = f"{indent}{emoji} {context_info} [{source_module}] {message}"
        
        # Logger le message
        log_method = getattr(cls._main_logger, level.lower(), cls._main_logger.info)
        log_method(formatted_message)
    
    @classmethod
    def cleanup_old_logs(cls, days_to_keep: int = None) -> None:
        """
        Nettoyer les anciens fichiers de logs.
        
        Args:
            days_to_keep: Nombre de jours à conserver (défaut: LOG_RETENTION_DAYS)
        """
        if not cls._configured:
            cls.configure_logging()
            
        if days_to_keep is None:
            days_to_keep = int(os.getenv('LOG_RETENTION_DAYS', '7'))
        
        cutoff_date = datetime.now() - timedelta(days=days_to_keep)
        log_dir = cls._config['log_dir']
        
        if not log_dir.exists():
            return
            
        for log_file in log_dir.glob('*.log*'):
            try:
                if log_file.stat().st_mtime < cutoff_date.timestamp():
                    log_file.unlink()
                    print(f"🗑️ Supprimé ancien fichier log: {log_file}")
            except Exception as e:
                print(f"⚠️ Erreur suppression log {log_file}: {e}")


# Fonctions utilitaires pour un usage simple
def get_logger(module_name: str, module_enabled_key: Optional[str] = None) -> logging.Logger:
    """
    Obtenir un logger unifié (fonction utilitaire).
    
    Args:
        module_name: Nom du module (ex: 'bing_extractor', 'preprocessing', etc.)
        module_enabled_key: Clé .env pour activer/désactiver (ex: 'LOG_PREPROCESSING_ENABLED')
    
    Returns:
        Logger configuré
    """
    return UnifiedLogger.get_logger(module_name, module_enabled_key)


# Fonction utilitaire supprimée - utilisez log_emoji() directement


# Loggers préconfigurés pour les modules principaux
def get_preprocessing_logger() -> logging.Logger:
    """Logger pour le module de prétraitement."""
    return get_logger('preprocessing', 'LOG_PREPROCESSING_ENABLED')


def get_extractor_logger() -> logging.Logger:
    """Logger pour les extracteurs."""
    return get_logger('extractor', 'LOG_EXTRACTOR_ENABLED')


def get_browser_logger() -> logging.Logger:
    """Logger pour les outils navigateur."""
    return get_logger('browser', 'LOG_BROWSER_ENABLED')


def get_ner_logger() -> logging.Logger:
    """Logger pour les outils NER.""" 
    return get_logger('ner', 'LOG_NER_ENABLED')


def get_crew_logger() -> logging.Logger:
    """Logger pour CrewAI."""
    return get_logger('crew', 'LOG_CREW_ENABLED')


# Fonctions simplifiées pour l'utilisation dans les modules - Interface simplifiée
def log_emoji(emoji: str, message: str, level: str = "info", thread_id: str = None) -> None:
    """
    Fonction simplifiée pour logger avec emoji dans le système centralisé et émettre sur le dashboard web.
    
    Args:
        emoji: Emoji à afficher
        message: Message à logger
        level: Niveau de log (info, warning, error, debug)
        thread_id: Identifiant du thread (pour logs de thread)
    """
    UnifiedLogger.log_centralized(emoji, message, "auto", level, 0)
    log_obj = {
        "timestamp": datetime.now().strftime("%H:%M:%S"),
        "level": level.upper(),
        "message": f"{emoji} {message}"
    }
    try:
        # Always emit logs, even if not in an async context
        if thread_id and emit_thread_log:
            try:
                loop = asyncio.get_running_loop()
                asyncio.create_task(emit_thread_log(thread_id, log_obj))
            except RuntimeError:
                asyncio.run(emit_thread_log(thread_id, log_obj))
        elif emit_app_log:
            try:
                loop = asyncio.get_running_loop()
                asyncio.create_task(emit_app_log(log_obj))
            except RuntimeError:
                asyncio.run(emit_app_log(log_obj))
    except Exception:
        pass

def log_section_start(emoji: str, message: str, section_id: str) -> None:
    """Démarrer une section avec indentation."""
    UnifiedLogger.log_centralized(emoji, message, section_id, "info", +1)

def log_section_end(section_id: str) -> None:
    """Terminer une section avec dé-indentation.""" 
    UnifiedLogger.log_centralized("", "", section_id, "info", -1)