"""Filtrage avancé, recherche et tri du module Users & Organization Teams.

Les listes HTML et les exports (CSV, Excel, PDF) appellent les mêmes fonctions :
un export contient donc exactement les lignes affichées par les filtres courants.
"""

from datetime import timedelta

from django.db.models import Count, F, Q
from django.utils import timezone
from django.utils.dateparse import parse_date

from .models import EventOrganizer, User

# --- Utilisateurs ----------------------------------------------------------

USER_SORT_OPTIONS = {
    "last_name": "Nom (A → Z)",
    "-last_name": "Nom (Z → A)",
    "first_name": "Prénom (A → Z)",
    "-first_name": "Prénom (Z → A)",
    "-created_at": "Plus récents",
    "created_at": "Plus anciens",
    "role": "Rôle (A → Z)",
    "-role": "Rôle (Z → A)",
    "-last_login": "Dernière connexion",
}
USER_DEFAULT_SORT = "last_name"
USER_ADVANCED_KEYS = (
    "business_role", "created_from", "created_to", "connexion", "phone", "affectation",
)
CONNEXION_CHOICES = [
    ("never", "Jamais connecté"),
    ("recent", "Connecté ces 30 derniers jours"),
    ("dormant", "Sans connexion depuis 90 jours"),
]
AFFECTATION_CHOICES = [
    ("with", "Affecté à au moins un événement"),
    ("without", "Organisateur sans affectation"),
]


def user_sort(params):
    sort = params.get("sort", USER_DEFAULT_SORT)
    return sort if sort in USER_SORT_OPTIONS else USER_DEFAULT_SORT


def _date(params, key):
    return parse_date(params.get(key, "") or "")


def filter_users(params):
    """Applique la recherche, les filtres et le tri de la liste des utilisateurs."""
    queryset = User.objects.all()

    # Recherche : chaque mot doit apparaître dans le nom, le prénom, l'email ou le téléphone.
    for word in params.get("q", "").split():
        queryset = queryset.filter(
            Q(first_name__icontains=word) | Q(last_name__icontains=word)
            | Q(email__icontains=word) | Q(phone__icontains=word)
        )

    if params.get("role") in User.Role.values:
        queryset = queryset.filter(role=params["role"])
    if params.get("status") in User.Status.values:
        queryset = queryset.filter(status=params["status"])

    business_role = params.get("business_role", "")
    if business_role in User.BusinessRole.values:
        queryset = queryset.filter(business_role=business_role)
    elif business_role == "none":
        queryset = queryset.filter(business_role="")

    created_from, created_to = _date(params, "created_from"), _date(params, "created_to")
    if created_from:
        queryset = queryset.filter(created_at__date__gte=created_from)
    if created_to:
        queryset = queryset.filter(created_at__date__lte=created_to)

    connexion = params.get("connexion", "")
    if connexion == "never":
        queryset = queryset.filter(last_login__isnull=True)
    elif connexion == "recent":
        queryset = queryset.filter(last_login__gte=timezone.now() - timedelta(days=30))
    elif connexion == "dormant":
        queryset = queryset.filter(last_login__lt=timezone.now() - timedelta(days=90))

    if params.get("phone") == "1":
        queryset = queryset.exclude(phone="")

    affectation = params.get("affectation", "")
    if affectation in ("with", "without"):
        queryset = queryset.annotate(n_assignments=Count("event_assignments"))
        if affectation == "with":
            queryset = queryset.filter(n_assignments__gt=0)
        else:
            queryset = queryset.filter(business_role=User.BusinessRole.ORGANIZER, n_assignments=0)

    sort = user_sort(params)
    tie_breaker = "first_name" if sort.lstrip("-") == "last_name" else "last_name"
    if sort == "-last_login":
        return queryset.order_by(F("last_login").desc(nulls_last=True), "last_name", "pk")
    return queryset.order_by(sort, tie_breaker, "pk")


def describe_user_filters(params):
    """Résumé lisible des filtres actifs (en-tête des rapports PDF)."""
    parts = []
    if params.get("q", "").strip():
        parts.append(f"recherche « {params['q'].strip()} »")
    labels = (
        ("role", dict(User.Role.choices)),
        ("status", dict(User.Status.choices)),
        ("business_role", {**dict(User.BusinessRole.choices), "none": "Sans rôle métier"}),
        ("connexion", dict(CONNEXION_CHOICES)),
        ("affectation", dict(AFFECTATION_CHOICES)),
    )
    for key, choices in labels:
        if params.get(key) in choices:
            parts.append(choices[params[key]])
    if _date(params, "created_from"):
        parts.append(f"créés depuis le {_date(params, 'created_from'):%d/%m/%Y}")
    if _date(params, "created_to"):
        parts.append(f"créés jusqu'au {_date(params, 'created_to'):%d/%m/%Y}")
    if params.get("phone") == "1":
        parts.append("avec téléphone")
    return ", ".join(parts) or "aucun filtre"


# --- Affectations des organisateurs ----------------------------------------

ASSIGNMENT_SORT_OPTIONS = {
    "-assigned_at": "Plus récentes",
    "assigned_at": "Plus anciennes",
    "user__last_name": "Organisateur (A → Z)",
    "-user__last_name": "Organisateur (Z → A)",
    "event__start_date": "Date de l’événement",
    "status": "Statut",
}
ASSIGNMENT_DEFAULT_SORT = "-assigned_at"
ASSIGNMENT_ADVANCED_KEYS = ("organizer", "task_status", "assigned_from", "assigned_to", "event_from", "event_to")


def can_manage_assignments(user):
    return user.is_authenticated and (
        user.is_administrator or user.business_role == User.BusinessRole.DIRECTOR
    )


def assignment_sort(params):
    sort = params.get("sort", ASSIGNMENT_DEFAULT_SORT)
    return sort if sort in ASSIGNMENT_SORT_OPTIONS else ASSIGNMENT_DEFAULT_SORT


def filter_assignments(params, user):
    """Affectations visibles par ``user`` (un organisateur ne voit que les siennes), filtrées et triées."""
    queryset = EventOrganizer.objects.select_related("user", "event", "assigned_by")
    if not can_manage_assignments(user):
        queryset = queryset.filter(user=user)

    for word in params.get("q", "").split():
        queryset = queryset.filter(
            Q(user__first_name__icontains=word) | Q(user__last_name__icontains=word)
            | Q(user__email__icontains=word) | Q(event__title__icontains=word)
            | Q(event__location__icontains=word) | Q(task__icontains=word)
        )
    if params.get("event", "").isdecimal():
        queryset = queryset.filter(event_id=int(params["event"]))
    if params.get("organizer", "").isdecimal():
        queryset = queryset.filter(user_id=int(params["organizer"]))
    if params.get("status") in EventOrganizer.Status.values:
        queryset = queryset.filter(status=params["status"])
    if params.get("permissions") in EventOrganizer.Permission.values:
        queryset = queryset.filter(permissions=params["permissions"])
    if params.get("task_status") in EventOrganizer.TaskStatus.values:
        queryset = queryset.filter(task_status=params["task_status"]).exclude(task="")

    for key, lookup in (
        ("assigned_from", "assigned_at__date__gte"), ("assigned_to", "assigned_at__date__lte"),
        ("event_from", "event__start_date__date__gte"), ("event_to", "event__start_date__date__lte"),
    ):
        value = _date(params, key)
        if value:
            queryset = queryset.filter(**{lookup: value})

    return queryset.order_by(assignment_sort(params), "pk")
