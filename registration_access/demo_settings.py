"""Réglages pour la vidéo : ouvrir le billet sur un téléphone du même Wi-Fi.

    python manage.py runserver 0.0.0.0:8000 --settings=registration_access.demo_settings

La base et les comptes restent ceux du projet. Le PC garde
http://localhost:8000 pour la porte (la caméra l'exige) et le téléphone ouvre
l'adresse affichée au démarrage. À utiliser uniquement sur un Wi-Fi de confiance.
"""

import socket

from fannflow.settings import *  # noqa: F401,F403


def _local_address():
    # Aucun paquet n'est envoyé : cela choisit seulement la carte réseau active.
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))
            return probe.getsockname()[0]
        except OSError:
            return "127.0.0.1"


LOCAL_ADDRESS = _local_address()
ALLOWED_HOSTS = ["localhost", "127.0.0.1", LOCAL_ADDRESS]
SITE_URL = f"http://{LOCAL_ADDRESS}:8000"
print(f"Adresse pour le téléphone : {SITE_URL}")
