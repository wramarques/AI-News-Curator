from enum import Enum

# === ENUM DE CLASSES ===
class RelevanceClass(str, Enum):
    PERTINENT = "pertinent"
    MOYEN = "moyen"
    HORS_SUJET = "hors_sujet"
    INCONNU="inconnu"
