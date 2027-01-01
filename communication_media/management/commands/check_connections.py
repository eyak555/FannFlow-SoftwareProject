"""Teste la clé IA et le canal Telegram, sans rien publier ni afficher de clé."""

import time

from django.core.management.base import BaseCommand

from communication_media import ai, publishing


class Command(BaseCommand):
    help = "Vérifie les connexions à l'IA et à Telegram."

    def handle(self, *args, **options):
        if not ai.is_configured():
            self.stdout.write("IA : non configurée (textes issus des modèles locaux).")
        else:
            started = time.monotonic()
            answer = ai.ask_json('Réponds uniquement en JSON : {"ok": true}', {"test": True}, timeout=30)
            if answer is None:
                self.stdout.write(self.style.ERROR(
                    "IA : échec. Erreur 400, 401 ou 403 : clé ou modèle à revoir ; 429 : limite atteinte ; "
                    "503 : service saturé, réessayez plus tard."
                ))
            else:
                self.stdout.write(self.style.SUCCESS(f"IA : OK ({time.monotonic() - started:.1f} s)."))

        if not publishing.is_configured():
            self.stdout.write("Telegram : non configuré (envoi simulé en démonstration).")
        else:
            problem = publishing.channel_problem()
            if problem:
                self.stdout.write(self.style.ERROR(f"Telegram : {problem}"))
            else:
                self.stdout.write(self.style.SUCCESS("Telegram : OK, le bot peut publier dans le canal."))
