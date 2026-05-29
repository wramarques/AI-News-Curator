from pathlib import Path


def find_project_root(marker_file="requirements.txt"):
    current = Path(__file__).resolve()
    for parent in current.parents:
        if (parent / marker_file).exists():
            return parent
    raise RuntimeError(f"Project root not found (no {marker_file} upward)")