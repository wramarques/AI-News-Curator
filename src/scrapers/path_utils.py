from __future__ import annotations

import os
from pathlib import Path


def _clean_env_path(value: str) -> str:
    return value.strip().strip('"').strip("'")


def resolve_env_file_path(env_var: str, fallback_relative: str) -> Path:
    """
    Resolve un chemin de fichier depuis une variable d'environnement, en restant
    compatible entre execution locale Windows et conteneur Linux.
    """
    src_root = Path(__file__).resolve().parents[1]
    raw_value = _clean_env_path(os.getenv(env_var, ""))

    candidates: list[Path] = []

    if raw_value:
        raw_path = Path(raw_value)

        # Chemin tel quel (absolu ou relatif au cwd)
        candidates.append(raw_path)
        if not raw_path.is_absolute():
            candidates.append(Path.cwd() / raw_path)

        # Normalisation heuristique d'un chemin Windows dans un runtime Linux Docker.
        normalized = raw_value.replace("\\", "/")
        lowered = normalized.lower()
        marker = "/src/"
        if marker in lowered:
            idx = lowered.index(marker)
            suffix = normalized[idx + len(marker):]
            candidates.append(src_root / suffix)

    # Fallback repository-relative
    fallback_path = Path(fallback_relative)
    candidates.append(Path.cwd() / fallback_path)
    candidates.append(src_root / fallback_path)

    for candidate in candidates:
        if candidate.exists() and candidate.is_file():
            return candidate.resolve()

    searched = "\n - ".join(str(p) for p in candidates)
    raise FileNotFoundError(
        f"Impossible de trouver le fichier pour {env_var}. Emplacements testes:\n - {searched}"
    )
