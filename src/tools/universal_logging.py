"""
Système de capture universelle de tous les logs - print() et logging
Redirige automatiquement toutes les sorties vers fichiers + console
"""

import sys
import logging
from datetime import datetime
from pathlib import Path
import inspect
from typing import TextIO


class TeeOutput:
    """Classe qui duplique la sortie vers console ET fichier"""
    
    def __init__(self, console_stream: TextIO, file_path: Path):
        self.console = console_stream
        self.file_path = file_path
        self.file_handle = None
        self._ensure_file_open()
    
    def _ensure_file_open(self):
        """S'assure que le fichier est ouvert en écriture"""
        if self.file_handle is None or self.file_handle.closed:
            self.file_path.parent.mkdir(parents=True, exist_ok=True)
            self.file_handle = open(self.file_path, 'a', encoding='utf-8')
    
    def write(self, text: str):
        """Écrit simultanément sur console et fichier"""
        # Écrire sur la console
        self.console.write(text)
        
        # Écrire dans le fichier avec timestamp si c'est une nouvelle ligne
        self._ensure_file_open()
        if text.strip():  # Ignorer les lignes vides
            timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            if text.endswith('\n'):
                self.file_handle.write(f"[{timestamp}] {text}")
            else:
                self.file_handle.write(f"[{timestamp}] {text}\n")
            self.file_handle.flush()  # Force l'écriture immédiate
    
    def flush(self):
        """Flush console et fichier"""
        self.console.flush()
        if self.file_handle:
            self.file_handle.flush()
    
    def close(self):
        """Ferme le fichier"""
        if self.file_handle:
            self.file_handle.close()


def get_main_script_name() -> str:
    """Détecte le script principal en cours d'exécution"""
    # Méthode 1: via sys.argv[0]
    if sys.argv and sys.argv[0]:
        main_script = Path(sys.argv[0]).stem
        if main_script not in ['python', 'py', '']:
            return main_script
    
    # Méthode 2: via la stack d'appels
    for frame_info in reversed(inspect.stack()):
        frame_filename = frame_info.filename
        if 'python' not in frame_filename.lower() and '__pycache__' not in frame_filename:
            script_name = Path(frame_filename).stem
            # Éviter les fichiers de bibliothèque
            if not script_name.startswith('_') and script_name not in ['logging_utils', 'tools_']:
                return script_name
    
    return "main_script"


def setup_universal_logging():
    """
    Configure la capture universelle de TOUS les logs (print + logging)
    """
    # Déterminer le script principal
    script_name = get_main_script_name()
    
    # Créer le dossier logs
    project_root = Path(__file__).parent.parent.parent
    logs_dir = project_root / "logs"
    logs_dir.mkdir(exist_ok=True)
    
    # Fichiers de log
    console_log_file = logs_dir / f"{script_name}_console.log"
    full_log_file = logs_dir / f"{script_name}_full.log"
    
    # Purger les anciens logs de cette session
    for log_file in [console_log_file, full_log_file]:
        if log_file.exists():
            log_file.unlink()
    
    # Rediriger stdout (print) vers fichier + console
    sys.stdout = TeeOutput(sys.__stdout__, console_log_file)
    
    # Rediriger stderr vers fichier + console  
    sys.stderr = TeeOutput(sys.__stderr__, console_log_file)
    
    # Configuration du logging Python pour TOUT capturer
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.DEBUG)
    
    # Supprimer les handlers existants
    for handler in root_logger.handlers[:]:
        root_logger.removeHandler(handler)
    
    # Handler pour fichier complet (tous niveaux)
    full_handler = logging.FileHandler(full_log_file, encoding='utf-8')
    full_handler.setLevel(logging.DEBUG)
    full_formatter = logging.Formatter(
        '[%(asctime)s] [%(name)s] [%(levelname)s] %(message)s'
    )
    full_handler.setFormatter(full_formatter)
    root_logger.addHandler(full_handler)
    
    # Handler pour console (info et plus)
    console_handler = logging.StreamHandler(sys.__stdout__)
    console_handler.setLevel(logging.INFO)
    console_formatter = logging.Formatter('%(levelname)s: %(message)s')
    console_handler.setFormatter(console_formatter)
    root_logger.addHandler(console_handler)
    
    print(f"🚀 Logging universel activé pour '{script_name}'")
    print(f"📁 Logs sauvegardés dans: {logs_dir.absolute()}")
    print(f"   📄 Console + print(): {console_log_file.name}")
    print(f"   📄 Logging complet: {full_log_file.name}")
    print("=" * 60)
    
    return {
        'script_name': script_name,
        'console_log': console_log_file,
        'full_log': full_log_file,
        'logs_dir': logs_dir
    }


def restore_original_output():
    """Restaure la sortie console originale"""
    if hasattr(sys.stdout, 'close'):
        sys.stdout.close()
    if hasattr(sys.stderr, 'close'):
        sys.stderr.close()
    
    sys.stdout = sys.__stdout__
    sys.stderr = sys.__stderr__


def with_universal_logging(func):
    """
    Décorateur pour activer automatiquement la capture universelle
    Usage: @with_universal_logging sur la fonction main()
    """
    def wrapper(*args, **kwargs):
        log_config = setup_universal_logging()
        try:
            return func(*args, **kwargs)
        finally:
            # Optionnel: restaurer à la fin
            pass  # Laisser actif pour voir les logs jusqu'à la fin
    return wrapper


def enable_for_script():
    """
    Active la capture universelle pour le script en cours
    À appeler en début de script principal
    """
    return setup_universal_logging()


# Auto-activation si importé directement
if __name__ != "__main__":
    # Ne pas auto-activer lors des imports, laisser le contrôle au script principal
    pass