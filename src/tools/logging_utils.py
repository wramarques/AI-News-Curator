"""
Utilitaires de logging pour le système de prétraitement
Permet de logger à la fois en console et dans des fichiers dédiés par script
"""

import os
import logging
import inspect
from datetime import datetime
from pathlib import Path
from typing import Optional


class AutoFlushFileHandler(logging.FileHandler):
    """
    Handler personnalisé qui force le flush après chaque écriture
    """
    def emit(self, record):
        super().emit(record)
        self.flush()  # Force l'écriture immédiate


def get_caller_script_name() -> str:
    """
    Récupère le nom du script appelant pour nommer le fichier de log
    """
    # Parcourir la stack pour trouver le script principal
    for frame_info in inspect.stack()[1:]:  # Ignorer cette fonction
        frame_filename = frame_info.filename
        filename = Path(frame_filename).name.lower()
        
        # Ignorer les fichiers internes (logging, tools, __init__)
        if not any(internal in filename for internal in [
            'logging_utils.py', 'tools_summarize.py', '__init__.py', 
            'tools_feed_extractor.py', 'tools_', 'logging.py'
        ]):
            script_name = Path(frame_filename).stem
            return script_name
    
    # Fallback si on ne trouve pas
    return "unknown_script"


def setup_dual_logger(hash_id: Optional[str] = None) -> logging.Logger:
    """
    Configure un logger qui écrit à la fois en console et dans un fichier dédié
    
    Args:
        hash_id: Identifiant hash pour filtrer les logs d'un contenu spécifique
    
    Returns:
        Logger configuré
    """
    # Déterminer le nom du script appelant
    script_name = get_caller_script_name()
    
    # Utiliser un chemin absolu pour le dossier logs
    current_dir = Path(__file__).parent.parent.parent  # Remonter à la racine du projet
    logs_dir = current_dir / "logs"
    logs_dir.mkdir(exist_ok=True)
    
    # Chemin du fichier de log
    log_file = logs_dir / f"{script_name}.log"
    
    # Configuration du logger avec nom unique
    logger_name = f"{script_name}_{hash_id[:8] if hash_id else 'general'}"
    logger = logging.getLogger(logger_name)
    logger.setLevel(logging.DEBUG)
    
    # Éviter les doublons de handlers
    if logger.handlers:
        logger.handlers.clear()
    
    # Format avec hash_id si fourni
    if hash_id:
        format_str = f'%(asctime)s - [{hash_id[:8]}] - %(levelname)s - %(message)s'
    else:
        format_str = '%(asctime)s - %(levelname)s - %(message)s'
    
    formatter = logging.Formatter(format_str)
    
    # Handler pour fichier avec flush automatique immédiat
    file_handler = AutoFlushFileHandler(log_file, encoding='utf-8', mode='a')
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)
    
    # Handler pour console
    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)
    
    return logger


def log_preprocessing_start(logger: logging.Logger, hash_id: str, title: str, content_size: int):
    """Log du début de prétraitement avec contexte"""
    logger.info(f"[🚀] DEBUT prétraitement - Hash: {hash_id}")
    logger.info(f"[📰] Titre: {title[:50]}...")
    logger.info(f"[📏] Taille initiale: {content_size} chars")


def log_preprocessing_decision(logger: logging.Logger, hash_id: str, should_preprocess: bool, threshold: int, size: int):
    """Log de la décision de prétraitement"""
    if should_preprocess:
        logger.info(f"[✅] Prétraitement REQUIS - Taille {size} > seuil {threshold}")
    else:
        logger.info(f"[⏭️] Prétraitement IGNORE - Taille {size} <= seuil {threshold}")


def log_preprocessing_result(logger: logging.Logger, hash_id: str, original_size: int, final_size: int, method: str):
    """Log du résultat de prétraitement"""
    reduction = ((original_size - final_size) / original_size * 100) if original_size > 0 else 0
    logger.info(f"[✅] Prétraitement TERMINE - {method}")
    logger.info(f"[📊] Réduction: {original_size} → {final_size} chars ({reduction:.1f}%)")


def log_preprocessing_error(logger: logging.Logger, hash_id: str, error: Exception, fallback_size: int):
    """Log d'erreur de prétraitement avec fallback"""
    logger.error(f"[❌] ERREUR prétraitement: {str(error)}")
    logger.warning(f"[🔄] Fallback vers troncature simple: {fallback_size} chars")


def log_cache_operation(logger: logging.Logger, hash_id: str, operation: str, file_path: str):
    """Log des opérations de cache"""
    logger.debug(f"[💾] Cache {operation}: {file_path}")


def log_extraction_context(logger: logging.Logger, hash_id: str, url: str, source: str, query: str):
    """Log du contexte d'extraction"""
    logger.info(f"[🔗] URL: {url}")
    logger.info(f"[📡] Source: {source} | Query: {query}")


# Fonction helper pour créer un logger avec hash
def create_hash_logger(hash_id: str) -> logging.Logger:
    """
    Crée un logger avec l'ID de hash intégré
    """
    return setup_dual_logger(hash_id)


# Fonction helper pour logs sans hash spécifique  
def create_general_logger() -> logging.Logger:
    """
    Crée un logger général sans hash spécifique
    """
    return setup_dual_logger()


def flush_all_loggers():
    """
    Force le flush de tous les loggers actifs
    """
    for logger_name in logging.Logger.manager.loggerDict:
        logger = logging.getLogger(logger_name)
        for handler in logger.handlers:
            if hasattr(handler, 'flush'):
                handler.flush()


def log_with_flush(logger: logging.Logger, level: str, message: str):
    """
    Log un message et force immédiatement l'écriture sur disque
    """
    getattr(logger, level.lower())(message)
    for handler in logger.handlers:
        if hasattr(handler, 'flush'):
            handler.flush()


def debug_log_system():
    """
    Fonction de debug pour vérifier le système de logging
    """
    script_name = get_caller_script_name()
    current_dir = Path(__file__).parent.parent.parent
    logs_dir = current_dir / "logs"
    
    print(f"🔍 Debug logging system:")
    print(f"   📁 Script détecté: {script_name}")
    print(f"   📁 Dossier logs: {logs_dir.absolute()}")
    print(f"   📁 Dossier existe: {logs_dir.exists()}")
    
    if logs_dir.exists():
        log_files = list(logs_dir.glob("*.log"))
        print(f"   📄 Fichiers log: {[f.name for f in log_files]}")
        
        for log_file in log_files:
            size = log_file.stat().st_size
            print(f"       {log_file.name}: {size} bytes")
    
    return logs_dir