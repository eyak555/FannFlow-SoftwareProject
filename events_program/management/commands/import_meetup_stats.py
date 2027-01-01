import csv
from datetime import date
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from events_program.models import MeetupTrainingEvent


def _parse_date(value):
    value = value.strip()
    try:
        return date.fromisoformat(value[:10])
    except ValueError as exc:
        raise ValueError("date invalide, format YYYY-MM-DD attendu") from exc


def _parse_boolean(value):
    normalized = value.strip().casefold()
    if normalized in {"true", "1", "yes", "oui"}:
        return True
    if normalized in {"false", "0", "no", "non"}:
        return False
    raise ValueError("is_remote doit être vrai ou faux")


def _parse_nonnegative_integer(value, field_name):
    try:
        number = int(value.strip())
    except (AttributeError, ValueError) as exc:
        raise ValueError(f"{field_name} doit être un nombre entier") from exc
    if number < 0:
        raise ValueError(f"{field_name} ne peut pas être négatif")
    return number


def _row_values(header, row):
    normalized_header = [
        column.strip().casefold().replace("_", "")
        for column in header
    ]
    if normalized_header == [
        "id",
        "name",
        "date",
        "isremote",
        "attendance",
        "rsvps",
        "waitlist",
    ] and len(row) == 8:
        # The supplied Meetup exporter writes URL before date but omits URL
        # from its header, shifting the remaining columns by one.
        return {
            "source_event_id": row[0],
            "name": row[1],
            "event_date": row[3],
            "is_remote": row[4],
            "attendance": row[5],
            "rsvps": row[6],
            "waitlist": row[7],
        }

    normalized_header = {column: index for index, column in enumerate(normalized_header)}

    def value(*names, default=""):
        for name in names:
            index = normalized_header.get(name.replace("_", ""))
            if index is not None and index < len(row):
                return row[index]
        return default

    return {
        "source_event_id": value("id", "event_id"),
        "name": value("name", "event_name", default="Événement Meetup"),
        "event_date": value("date", "event_date", "local_date"),
        "is_remote": value("is_remote", "isremote"),
        "attendance": value("attendance", "attended"),
        "rsvps": value("rsvps", "yes_rsvp_count"),
        "waitlist": value("waitlist", "waitlist_count", default="0"),
    }


def read_meetup_events(csv_path):
    path = Path(csv_path)
    if not path.is_file():
        raise CommandError(f"Fichier CSV introuvable : {path}")

    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream)
            header = next(reader, None)
            if not header:
                raise CommandError("Le CSV est vide.")

            events = []
            seen_ids = set()
            for line_number, row in enumerate(reader, start=2):
                if not row or not any(cell.strip() for cell in row):
                    continue
                try:
                    values = _row_values(header, row)
                    source_event_id = values["source_event_id"].strip()
                    if not source_event_id:
                        raise ValueError("identifiant d’événement manquant")
                    if len(source_event_id) > 100:
                        raise ValueError("identifiant d’événement trop long")
                    if source_event_id in seen_ids:
                        raise ValueError(
                            f"identifiant d’événement dupliqué : {source_event_id}"
                        )
                    seen_ids.add(source_event_id)
                    events.append(
                        {
                            "source_event_id": source_event_id,
                            "name": values["name"].strip()[:200]
                            or "Événement Meetup",
                            "event_date": _parse_date(values["event_date"]),
                            "is_remote": _parse_boolean(values["is_remote"]),
                            "attendance": _parse_nonnegative_integer(
                                values["attendance"], "attendance"
                            ),
                            "rsvps": _parse_nonnegative_integer(
                                values["rsvps"], "rsvps"
                            ),
                            "waitlist": _parse_nonnegative_integer(
                                values["waitlist"], "waitlist"
                            ),
                        }
                    )
                except (KeyError, ValueError) as exc:
                    raise CommandError(
                        f"Ligne {line_number} invalide : {exc}"
                    ) from exc
    except (OSError, UnicodeError, csv.Error) as exc:
        raise CommandError(f"Impossible de lire le CSV : {exc}") from exc

    if not events:
        raise CommandError("Le CSV ne contient aucun événement exploitable.")
    return events


class Command(BaseCommand):
    help = (
        "Importe uniquement les statistiques agrégées d’événements depuis "
        "un CSV Meetup (aucun fichier de participants)."
    )

    def add_arguments(self, parser):
        parser.add_argument("csv_path", help="Chemin du fichier agrégé events.csv")

    @transaction.atomic
    def handle(self, *_args, **options):
        events = read_meetup_events(options["csv_path"])
        created = 0
        updated = 0
        for event in events:
            _, was_created = MeetupTrainingEvent.objects.update_or_create(
                source_event_id=event["source_event_id"],
                defaults=event,
            )
            created += int(was_created)
            updated += int(not was_created)

        self.stdout.write(
            self.style.SUCCESS(
                f"Import terminé : {created} créé(s), {updated} mis à jour."
            )
        )
