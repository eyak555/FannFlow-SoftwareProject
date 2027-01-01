"""Lecture du fichier de clés de la démonstration (voir demo_settings.py)."""

import os


def load_keys(path):
    """Lit NOM=valeur ; seules les variables FANNFLOW_ remplies sont prises."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, separator, value = line.strip().partition("=")
        value = value.strip().strip("\"'")
        if separator and value and name.strip().startswith("FANNFLOW_"):
            os.environ[name.strip()] = value
