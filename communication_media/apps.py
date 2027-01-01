from django.apps import AppConfig


class CommunicationMediaConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'communication_media'

    def ready(self):
        from . import signals  # noqa: F401 - branche l'Effet Domino
