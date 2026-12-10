from django.core.management.base import BaseCommand

from registration_access.services import process_expired_waitlist_offers


class Command(BaseCommand):
    help = "Expire old waitlist offers and offer released places to the next participants."

    def handle(self, *args, **options):
        expired_count = process_expired_waitlist_offers()
        self.stdout.write(
            self.style.SUCCESS(
                f"Processed {expired_count} expired waitlist offer(s)."
            )
        )
