"""Réglages de démonstration du Module 6 : base et fichiers séparés.

    python manage.py migrate --settings=communication_media.demo_settings
    python manage.py runserver --settings=communication_media.demo_settings

Tout est écrit dans ``demo_data/`` à la racine du projet, jamais dans
``db.sqlite3`` ni dans ``media/``. Ce dossier est ignoré par Git grâce aux
règles existantes du .gitignore (``db.sqlite3`` et ``media/``).
Supprimer ``demo_data/`` remet la démonstration à zéro.

Les clés (IA, Telegram) se mettent dans ``demo_data/.env``, une par ligne
(NOM=valeur). Git ignore ce fichier : ne jamais les écrire ailleurs.
Vérification sans rien publier :

    python manage.py check_connections --settings=communication_media.demo_settings
"""

from pathlib import Path

from communication_media.keys import load_keys

# Avant les réglages communs : eux aussi lisent les clés dans l'environnement.
load_keys(Path(__file__).resolve().parent.parent / "demo_data" / ".env")

from fannflow.settings import *  # noqa: E402,F401,F403
from fannflow.settings import BASE_DIR  # noqa: E402

DEMO_DIR = BASE_DIR / "demo_data"
DEMO_DIR.mkdir(exist_ok=True)

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": DEMO_DIR / "db.sqlite3",
    }
}

MEDIA_ROOT = DEMO_DIR / "media"

# Sans bot Telegram, l'envoi est simulé et affiché comme « Simulation ».
COMMUNICATION_SIMULATED_CHANNEL = True
