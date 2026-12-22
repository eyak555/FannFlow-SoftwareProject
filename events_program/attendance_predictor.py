from dataclasses import dataclass
from datetime import date
from math import sqrt
from pathlib import Path
from functools import lru_cache
from pickle import UnpicklingError

import joblib
import numpy as np
from django.conf import settings
from django.utils import timezone
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import TimeSeriesSplit

from .models import Event, MeetupTrainingEvent


MIN_TRAINING_EVENTS = 10
MODEL_NAME = "Random Forest"
BASELINE_NAME = "Taux moyen de présence"
FEATURE_NAMES = (
    "RSVP confirmés",
    "Liste d’attente",
    "Format à distance",
    "Mois",
    "Jour de la semaine",
)
ARTIFACT_VERSION = 2


class AttendancePredictorError(Exception):
    pass


@dataclass(frozen=True)
class TrainingEvent:
    event_date: date
    rsvps: int
    attendance: int
    waitlist: int = 0
    is_remote: bool = False
    capacity: int | None = None


def _features(event):
    return [
        event.rsvps,
        event.waitlist,
        int(event.is_remote),
        event.event_date.month,
        event.event_date.weekday(),
    ]


def _bounded_prediction(value, event):
    maximum = event.rsvps + event.waitlist
    if event.capacity is not None:
        maximum = min(maximum, event.capacity)
    return float(np.clip(value, 0, maximum))


def _show_rate_baseline(training_events, event):
    total_rsvps = sum(item.rsvps for item in training_events)
    if not total_rsvps:
        raise AttendancePredictorError(
            "Les données historiques ne contiennent aucun RSVP exploitable."
        )
    show_rate = sum(item.attendance for item in training_events) / total_rsvps
    return _bounded_prediction(show_rate * event.rsvps, event)


def _score_predictions(actual, predicted):
    return {
        "mae": round(float(mean_absolute_error(actual, predicted)), 2),
        "rmse": round(sqrt(float(mean_squared_error(actual, predicted))), 2),
        "r2": round(float(r2_score(actual, predicted)), 3),
    }


def _artifact_path(model_path=None):
    return Path(model_path or settings.ATTENDANCE_PREDICTOR_MODEL_PATH)


@lru_cache(maxsize=4)
def _load_artifact(path, modified_ns):
    return joblib.load(path)


def train_model(training_events, *, model_path=None, synthetic_demo=False):
    events = sorted(
        (
            event
            for event in training_events
            if event.rsvps > 0 and event.attendance >= 0
        ),
        key=lambda event: event.event_date,
    )
    if len(events) < MIN_TRAINING_EVENTS:
        raise AttendancePredictorError(
            f"Données insuffisantes : {len(events)} événements historiques utilisables, "
            f"il en faut au moins {MIN_TRAINING_EVENTS} pour évaluer le modèle."
        )

    features = np.asarray([_features(event) for event in events], dtype=float)
    labels = np.asarray([event.attendance for event in events], dtype=float)
    splitter = TimeSeriesSplit(n_splits=3)
    baseline_actual = []
    baseline_predictions = []
    model_actual = []
    model_predictions = []

    for train_indices, test_indices in splitter.split(features):
        fold_events = [events[index] for index in train_indices]
        baseline_actual.extend(labels[test_indices])
        baseline_predictions.extend(
            _show_rate_baseline(fold_events, events[index])
            for index in test_indices
        )

        model = RandomForestRegressor(
            n_estimators=200,
            min_samples_leaf=2,
            random_state=42,
            n_jobs=1,
        )
        model.fit(features[train_indices], labels[train_indices])
        model_actual.extend(labels[test_indices])
        model_predictions.extend(
            _bounded_prediction(
                model.predict(features[index].reshape(1, -1))[0],
                events[index],
            )
            for index in test_indices
        )

    metrics = {
        BASELINE_NAME: _score_predictions(baseline_actual, baseline_predictions),
        MODEL_NAME: _score_predictions(model_actual, model_predictions),
    }
    if metrics[MODEL_NAME]["mae"] < metrics[BASELINE_NAME]["mae"]:
        estimator = RandomForestRegressor(
            n_estimators=200,
            min_samples_leaf=2,
            random_state=42,
            n_jobs=1,
        )
        estimator.fit(features, labels)
        selected_name = MODEL_NAME
        importances = [
            {"feature": name, "importance": round(float(value), 4)}
            for name, value in zip(FEATURE_NAMES, estimator.feature_importances_)
        ]
        importances.sort(key=lambda row: row["importance"], reverse=True)
    else:
        estimator = None
        selected_name = BASELINE_NAME
        importances = []

    total_rsvps = sum(event.rsvps for event in events)
    artifact = {
        "version": ARTIFACT_VERSION,
        "estimator": estimator,
        "selected_model": selected_name,
        "metrics": metrics,
        "training_events": len(events),
        "evaluated_events": len(model_actual),
        "baseline_show_rate": sum(event.attendance for event in events) / total_rsvps,
        "show_rate": round(
            sum(min(event.attendance, event.rsvps) for event in events)
            / total_rsvps
            * 100,
            1,
        ),
        "uncertainty_mae": metrics[selected_name]["mae"],
        "feature_importances": importances,
        "synthetic_demo": synthetic_demo,
        "trained_at": timezone.now().isoformat(),
    }
    path = _artifact_path(model_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(artifact, path)
    return {key: value for key, value in artifact.items() if key != "estimator"}


def predict_attendance(target_event, *, model_path=None):
    path = _artifact_path(model_path)
    if not path.is_file():
        raise AttendancePredictorError(
            "Aucun modèle entraîné n’est disponible. Exécutez "
            "« python manage.py train_attendance_predictor »."
        )
    try:
        artifact = _load_artifact(str(path), path.stat().st_mtime_ns)
    except (OSError, EOFError, TypeError, ValueError, UnpicklingError) as exc:
        raise AttendancePredictorError(
            "Le modèle sauvegardé ne peut pas être chargé. "
            "Réentraînez-le avec la commande de gestion."
        ) from exc
    if not isinstance(artifact, dict):
        raise AttendancePredictorError(
            "Le modèle sauvegardé est invalide ; réentraînez-le."
        )
    required_keys = {
        "version",
        "estimator",
        "selected_model",
        "metrics",
        "training_events",
        "evaluated_events",
        "baseline_show_rate",
        "show_rate",
        "uncertainty_mae",
        "feature_importances",
        "synthetic_demo",
        "trained_at",
    }
    if not required_keys.issubset(artifact):
        raise AttendancePredictorError(
            "Le modèle sauvegardé est incomplet ; réentraînez-le."
        )
    if artifact.get("version") != ARTIFACT_VERSION:
        raise AttendancePredictorError(
            "Le modèle sauvegardé est incompatible ; réentraînez-le."
        )
    if artifact["selected_model"] not in {MODEL_NAME, BASELINE_NAME}:
        raise AttendancePredictorError(
            "Le modèle sauvegardé utilise une méthode inconnue ; réentraînez-le."
        )

    if artifact["selected_model"] == MODEL_NAME:
        estimator = artifact["estimator"]
        if estimator is None:
            raise AttendancePredictorError(
                "Le modèle de prévision est incomplet ; réentraînez-le."
            )
        prediction = estimator.predict(
            np.asarray(_features(target_event), dtype=float).reshape(1, -1)
        )[0]
        predicted_attendance = _bounded_prediction(prediction, target_event)
    else:
        predicted_attendance = _bounded_prediction(
            artifact["baseline_show_rate"] * target_event.rsvps,
            target_event,
        )

    predicted_attendance = int(round(predicted_attendance))
    expected_registered_attendance = min(predicted_attendance, target_event.rsvps)
    no_shows = max(target_event.rsvps - expected_registered_attendance, 0)
    return {
        "predicted_attendance": predicted_attendance,
        "predicted_no_shows": no_shows,
        "attendance_rate": round(
            expected_registered_attendance / target_event.rsvps * 100,
            1,
        )
        if target_event.rsvps
        else 0,
        "no_show_rate": round(no_shows / target_event.rsvps * 100, 1)
        if target_event.rsvps
        else 0,
        "selected_model": artifact["selected_model"],
        "metrics": artifact["metrics"],
        "training_events": artifact["training_events"],
        "evaluated_events": artifact["evaluated_events"],
        "show_rate": artifact["show_rate"],
        "uncertainty_mae": artifact["uncertainty_mae"],
        "feature_importances": artifact["feature_importances"],
        "synthetic_demo": artifact["synthetic_demo"],
        "trained_at": artifact["trained_at"],
    }


def load_training_events():
    from django.db.models import Count

    from registration_access.models import Attendance, Registration

    events = [
        TrainingEvent(
            event_date=record.event_date,
            rsvps=record.rsvps,
            attendance=record.attendance,
            waitlist=record.waitlist,
            is_remote=record.is_remote,
        )
        for record in MeetupTrainingEvent.objects.all()
    ]

    confirmed_by_event = dict(
        Registration.objects.filter(status=Registration.STATUS_CONFIRMED)
        .values("event_id")
        .annotate(total=Count("pk"))
        .values_list("event_id", "total")
    )
    attended_by_event = dict(
        Attendance.objects.filter(
            check_in__isnull=False,
            ticket__registration__status=Registration.STATUS_CONFIRMED,
        )
        .values("ticket__registration__event_id")
        .annotate(total=Count("pk"))
        .values_list("ticket__registration__event_id", "total")
    )
    completed_events = Event.objects.filter(
        status=Event.Status.PUBLISHED,
        end_date__lt=timezone.now(),
    ).order_by("end_date", "pk")
    for event in completed_events:
        rsvps = confirmed_by_event.get(event.pk, 0)
        attendance = attended_by_event.get(event.pk, 0)
        if rsvps and attendance:
            events.append(
                TrainingEvent(
                    event_date=timezone.localtime(event.start_date).date(),
                    rsvps=rsvps,
                    attendance=attendance,
                    is_remote=False,
                )
            )
    return events
