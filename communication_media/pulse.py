"""Pouls des publications : ce qui amène vraiment des visites.

Chaque publication a son lien suivi. On compte ses visites pendant 48 heures,
puis on compare les plateformes et les moments de la journée.

Avec peu de publications, une moyenne trompe : une seule publication chanceuse
passerait première. On utilise donc un modèle bayésien Gamma-Poisson : chaque
option part de la moyenne générale et ne s'en éloigne qu'à mesure que les
données s'accumulent. La confiance affichée est la probabilité que l'option
soit la meilleure, estimée par 4 000 tirages.

Le modèle de Poisson suppose des publications régulières. En réalité, leurs
visites varient bien plus : le sujet, l'image ou l'heure comptent aussi. On
mesure cette dispersion et on réduit d'autant le poids des données, sinon la
confiance affichée serait exagérée.

Ce sont des visites observées, pas une preuve de cause à effet.
"""

import random
from collections import defaultdict
from datetime import timedelta

from django.db.models import Count, F, Q
from django.utils import timezone

from registration_access.models import Registration

from .models import LinkClick, Publication

WINDOW = timedelta(hours=48)
MIN_POSTS = 3       # publications par option
MIN_CLICKS = 20     # visites au total
STRONG = 0.80       # confiance à partir de laquelle on recommande
DRAWS = 4000

# (clé, libellé, première heure, heure proposée)
MOMENTS = (
    ("nuit", "Nuit (0 h – 6 h)", 0, 5),
    ("matin", "Matin (6 h – 12 h)", 6, 9),
    ("apres_midi", "Après-midi (12 h – 18 h)", 12, 13),
    ("soir", "Soir (18 h – 24 h)", 18, 19),
)


def moment_of(date):
    hour = timezone.localtime(date).hour
    return next(moment for moment in reversed(MOMENTS) if hour >= moment[2])


def measured_posts():
    """Publications avec 48 heures de recul, et leurs visites sur cette durée."""
    return list(
        Publication.objects.filter(
            status=Publication.Status.PUBLISHED,
            tracked_link__isnull=False,
            publication_date__lte=timezone.now() - WINDOW,
        )
        .select_related("event")
        .annotate(
            n_clicks=Count(
                "tracked_link__clicks",
                filter=Q(
                    tracked_link__clicks__clicked_at__gte=F("publication_date"),
                    tracked_link__clicks__clicked_at__lt=F("publication_date") + WINDOW,
                ),
            )
        )
        .order_by("-publication_date")
    )


def dispersion(groups):
    """Variance observée / variance de Poisson ; jamais moins de 1."""
    excess = freedom = 0
    for clicks in groups:
        mean = sum(clicks) / len(clicks)
        freedom += len(clicks) - 1
        if mean:
            excess += sum((value - mean) ** 2 for value in clicks) / mean
    return max(1, excess / freedom) if freedom else 1


def percent_text(probability):
    """Une estimation n'est jamais certaine : pas de 0 % ni de 100 %."""
    if probability > 0.99:
        return "plus de 99 %"
    return "moins de 1 %" if probability < 0.01 else f"{round(probability * 100)} %"


def compare(groups):
    """Classe des options {clé: [visites par publication]}."""
    ready = {key: clicks for key, clicks in groups.items() if len(clicks) >= MIN_POSTS}
    total = sum(sum(clicks) for clicks in ready.values())
    if len(ready) < 2 or total < MIN_CLICKS:
        return []
    mean = total / sum(len(clicks) for clicks in ready.values())
    spread = dispersion(ready.values())
    # A priori : l'équivalent d'une publication dans la moyenne générale.
    posterior = {
        key: ((mean + sum(clicks)) / spread, (1 + len(clicks)) / spread) for key, clicks in ready.items()
    }
    generator = random.Random(0)  # mêmes données, même résultat affiché
    draws = {
        key: [generator.gammavariate(shape, 1 / rate) for _ in range(DRAWS)]
        for key, (shape, rate) in posterior.items()
    }
    wins = defaultdict(int)
    for values in zip(*draws.values()):
        wins[max(zip(values, draws))[1]] += 1
    rows = []
    for key, (shape, rate) in posterior.items():
        ordered = sorted(draws[key])
        rows.append({
            "key": key,
            "posts": len(ready[key]),
            "expected": shape / rate,
            "low": ordered[DRAWS // 10],
            "high": ordered[-DRAWS // 10],
            "confidence": wins[key] / DRAWS,
        })
    return sorted(rows, key=lambda row: -row["expected"])


def analyse(posts):
    platforms, moments = defaultdict(list), defaultdict(list)
    for post in posts:
        platforms[post.platform].append(post.n_clicks)
        moments[moment_of(post.publication_date)[0]].append(post.n_clicks)
    labels = {key: label for key, label, _start, _hour in MOMENTS}
    platform_rows, moment_rows = compare(platforms), compare(moments)
    for row in platform_rows:
        row["label"] = Publication.Platform(row["key"]).label
    for row in moment_rows:
        row["label"] = labels[row["key"]]
    for rows in (platform_rows, moment_rows):
        top = max((row["high"] for row in rows), default=0) or 1
        for row in rows:
            row["percent"] = percent_text(row["confidence"])
            row["bar"] = round(row["expected"] / top * 100)
    return platform_rows, moment_rows


def recommendation(rows):
    """La meilleure option si les données suffisent, sinon None."""
    best = max(rows, key=lambda row: row["confidence"], default=None)
    return best if best and best["confidence"] >= STRONG else None


def best_hour(default=18):
    """Heure utilisée par le planificateur ; ``None`` appris → valeur par défaut."""
    best = recommendation(analyse(measured_posts())[1])
    if best is None:
        return default, False
    return next(hour for key, _label, _start, hour in MOMENTS if key == best["key"]), True


def with_registrations(posts):
    """Ajoute les inscriptions 48 h avant et après chaque publication."""
    for post in posts:
        dates = Registration.objects.filter(event_id=post.event_id).exclude(
            status=Registration.STATUS_CANCELLED
        )
        when = post.publication_date
        post.before = dates.filter(registration_date__gte=when - WINDOW, registration_date__lt=when).count()
        post.after = dates.filter(registration_date__gte=when, registration_date__lt=when + WINDOW).count()
    return posts


def has_simulated_data():
    return LinkClick.objects.filter(simulated=True).exists()
