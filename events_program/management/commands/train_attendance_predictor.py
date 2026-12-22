import random
from datetime import date, timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from events_program.attendance_predictor import (
    AttendancePredictorError,
    TrainingEvent,
    load_training_events,
    train_model,
)


def _synthetic_demo_events():
    randomizer = random.Random(42)
    first_day = date(2022, 1, 1)
    events = []
    for index in range(120):
        event_date = first_day + timedelta(days=index * 11)
        rsvps = randomizer.randint(30, 400)
        waitlist = randomizer.randint(0, 40)
        is_remote = index % 3 == 0
        seasonal_effect = 0.08 if event_date.month in {4, 5, 9, 10} else 0
        remote_effect = -0.05 if is_remote else 0
        attendance_rate = (
            0.56 + seasonal_effect + remote_effect + randomizer.uniform(-0.12, 0.12)
        )
        attendance = round(rsvps * attendance_rate + waitlist * 0.15)
        attendance = min(max(attendance, 0), rsvps + waitlist)
        events.append(
            TrainingEvent(
                event_date=event_date,
                rsvps=rsvps,
                attendance=attendance,
                waitlist=waitlist,
                is_remote=is_remote,
            )
        )
    return events


class Command(BaseCommand):
    help = "Entraîne, évalue et sauvegarde le modèle de prévision d’affluence."

    def add_arguments(self, parser):
        parser.add_argument(
            "--synthetic-demo",
            action="store_true",
            help="Entraîne sur des données synthétiques clairement marquées comme démo.",
        )

    def handle(self, *_args, **options):
        synthetic_demo = options["synthetic_demo"]
        training_events = (
            _synthetic_demo_events()
            if synthetic_demo
            else load_training_events()
        )
        try:
            result = train_model(
                training_events,
                synthetic_demo=synthetic_demo,
            )
        except AttendancePredictorError as exc:
            raise CommandError(
                f"{exc} Importez d’abord un CSV agrégé avec "
                "« python manage.py import_meetup_stats events.csv » "
                "ou utilisez --synthetic-demo pour une démonstration."
            ) from exc

        model_path = settings.ATTENDANCE_PREDICTOR_MODEL_PATH
        self.stdout.write(
            self.style.SUCCESS(
                f"Modèle {result['selected_model']} entraîné sur "
                f"{result['training_events']} événements "
                f"({'SYNTHÉTIQUES — DÉMO' if synthetic_demo else 'réels'}). "
                f"Modèle sauvegardé : {model_path}"
            )
        )
        for model_name, scores in result["metrics"].items():
            self.stdout.write(
                f"{model_name} — MAE {scores['mae']}, "
                f"RMSE {scores['rmse']}, R² {scores['r2']}"
            )
