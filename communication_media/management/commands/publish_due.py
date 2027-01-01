"""Envoie les publications Telegram dont l'heure est arrivée.

    python manage.py publish_due            une seule fois
    python manage.py publish_due --watch    vérifie toutes les 15 secondes
"""

import time

from django.core.management.base import BaseCommand

from communication_media import publishing


class Command(BaseCommand):
    help = "Envoie sur Telegram les publications programmées arrivées à l'heure."

    def add_arguments(self, parser):
        parser.add_argument("--watch", action="store_true", help="Reste actif (Ctrl+C pour arrêter).")

    def handle(self, *args, **options):
        shown = {}
        while True:
            for publication, result in publishing.publish_due(publishing.base_url()):
                if shown.get(publication.pk) != result:  # n'affiche que les nouveautés
                    self.stdout.write(f"{publication} : {result}")
                    shown[publication.pk] = result
            if not options["watch"]:
                break
            try:
                time.sleep(15)
            except KeyboardInterrupt:
                break
