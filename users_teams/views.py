from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth import views as auth_views
from django.contrib.messages.views import SuccessMessageMixin
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse, reverse_lazy
from django.views.generic import CreateView, DeleteView, DetailView, FormView, ListView, TemplateView, UpdateView, View

from core.access import can_access_namespace

from core.placeholders import render_crud_placeholder
from core.services import dashboard_data
from .entities import MODULE
from . import exports, services
from .filters import (
    AFFECTATION_CHOICES, ASSIGNMENT_ADVANCED_KEYS, ASSIGNMENT_SORT_OPTIONS, CONNEXION_CHOICES,
    USER_ADVANCED_KEYS, USER_SORT_OPTIONS, assignment_sort, can_manage_assignments, describe_user_filters,
    filter_assignments, filter_users, user_sort,
)
from .forms import (
    EventOrganizerAssignForm, EventOrganizerUpdateForm, LoginForm, PasswordSettingsForm, ProfileForm, assignable_events,
    RegisterForm, UserCreateForm, UserUpdateForm,
)
from .models import AccountActivity, EventOrganizer, User
from .oauth import LocalhostForOAuthMixin, oauth_providers
from .permissions import AdministratorRequiredMixin, ManagementAccessRequiredMixin

USER_ENTITY = next(entity for entity in MODULE["entities"] if entity["slug"] == "users")


def get_home_url_for(user):
    """Redirection après connexion selon le rôle."""
    if can_access_namespace(user, "users_teams", "home"):
        return reverse("users_teams:home")
    if can_access_namespace(user, "sponsors_finance", "home"):
        return reverse("sponsors_finance:home")
    return reverse("core:home")


# --- Authentification ----------------------------------------------------


class LoginView(LocalhostForOAuthMixin, auth_views.LoginView):
    template_name = "users_teams/auth/login.html"
    authentication_form = LoginForm
    redirect_authenticated_user = True
    extra_context = {"page_title": "Connexion", "module": MODULE}

    def get_default_redirect_url(self):
        return get_home_url_for(self.request.user)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["oauth_providers"] = oauth_providers(self.request)
        return context

    def form_valid(self, form):
        response = super().form_valid(form)
        # L'espace de gestion salue déjà l'utilisateur : pas de message en double.
        if not form.get_user().has_management_access:
            messages.success(self.request, f"Bienvenue, {form.get_user().first_name} !")
        return response


class LogoutView(auth_views.LogoutView):
    """Déconnexion en POST uniquement (protection CSRF)."""

    def post(self, request, *args, **kwargs):
        response = super().post(request, *args, **kwargs)
        messages.info(request, "Vous êtes déconnecté.")
        return response


class RegisterView(LocalhostForOAuthMixin, CreateView):
    """Inscription publique réservée aux participants."""

    model = User
    form_class = RegisterForm
    template_name = "users_teams/auth/register.html"
    extra_context = {
        "page_title": "Créer un compte participant",
        "page_intro": "Inscrivez-vous pour réserver vos places et acheter vos billets.",
        "module": MODULE,
    }

    def dispatch(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            return redirect(get_home_url_for(request.user))
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["oauth_providers"] = oauth_providers(self.request)
        return context

    def form_valid(self, form):
        user = form.save()
        login(self.request, user, backend="django.contrib.auth.backends.ModelBackend")
        messages.success(self.request, "Votre compte participant a été créé. Bienvenue sur FannFlow !")
        return redirect(get_home_url_for(user))


class PasswordForgottenView(TemplateView):
    """Sprint 1 : pas d'envoi d'email, la réinitialisation passe par un administrateur."""

    template_name = "users_teams/auth/password_forgotten.html"
    extra_context = {"page_title": "Mot de passe oublié", "module": MODULE}


# --- Espace de gestion ---------------------------------------------------


class DashboardView(ManagementAccessRequiredMixin, TemplateView):
    """Administrateur : tableau de bord du Module 1.
    Directeur / organisateur : tableau de bord opérationnel."""

    def get_template_names(self):
        if self.request.user.is_administrator:
            return ["users_teams/dashboard_admin.html"]
        return ["users_teams/dashboard.html"]

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if self.request.user.is_administrator:
            context.update(module=MODULE, page_title="Tableau de bord", admin=services.admin_dashboard())
            return context
        context.update(
            module=MODULE,
            page_title="Tableau de bord",
            page_intro=MODULE["summary"],
            stats={
                "total": User.objects.count(),
                "active": User.objects.filter(status=User.Status.ACTIVE).count(),
                "admins": User.objects.filter(role=User.Role.ADMIN).count(),
                "team": User.objects.exclude(business_role="").count(),
            },
            dashboard=dashboard_data(self.request.user),
        )
        return context


# Point d'entrée attendu par core.routing.crud_patterns (route « home »).
module_home = DashboardView.as_view()


def crud_placeholder(request, entity, action, pk=None):
    """Entités du module pas encore développées (profils, équipes…)."""
    return render_crud_placeholder(request, MODULE, entity, action, pk)


# --- CRUD Utilisateur (administrateurs uniquement) -----------------------


class UserContextMixin(AdministratorRequiredMixin):
    model = User
    page_title = ""

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(module=MODULE, entity=USER_ENTITY, page_title=self.page_title)
        return context


class PageSizeMixin:
    """Pagination réglable (?per_page=) compatible avec core/components/pagination.html."""

    page_size_options = (10, 25, 50, 100)
    default_page_size = 10

    def get_page_size(self):
        try:
            size = int(self.request.GET.get("per_page", self.default_page_size))
        except (TypeError, ValueError):
            return self.default_page_size
        return size if size in self.page_size_options else self.default_page_size

    def get_paginate_by(self, queryset):
        return self.get_page_size()

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        params = self.request.GET.copy()
        params.pop(self.page_kwarg, None)
        params["per_page"] = str(self.get_page_size())
        filters_only = self.request.GET.copy()
        filters_only.pop(self.page_kwarg, None)
        filters_only.pop("per_page", None)
        context.update(
            pagination_query=params.urlencode(),
            pagination_filters=list(filters_only.items()),
            page_size_options=self.page_size_options,
            selected_page_size=self.get_page_size(),
            # Paramètres des liens d'export : les mêmes filtres, sans la page.
            export_query=filters_only.urlencode(),
        )
        return context


class UserListView(UserContextMixin, PageSizeMixin, ListView):
    template_name = "users_teams/user_list.html"
    context_object_name = "users"
    page_title = "Utilisateurs"

    def get_queryset(self):
        return filter_users(self.request.GET)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        params = self.request.GET
        sort = user_sort(params)
        sortable = ("last_name", "first_name", "created_at", "role")
        filter_keys = ("q", "role", "status", *USER_ADVANCED_KEYS)
        context.update(
            # Cliquer sur une colonne déjà triée inverse l'ordre.
            next_sort={field: f"-{field}" if sort == field else field for field in sortable},
            sort_arrows={
                field: " ↑" if sort == field else " ↓" if sort == f"-{field}" else ""
                for field in sortable
            },
            filters={**{key: params.get(key, "") for key in filter_keys}, "sort": sort},
            advanced_active=any(params.get(key) for key in USER_ADVANCED_KEYS),
            # ?avance=1 ouvre simplement le panneau (lien du tableau de bord).
            advanced_open=params.get("avance") == "1",
            business_role_choices=User.BusinessRole.choices,
            connexion_choices=CONNEXION_CHOICES,
            affectation_choices=AFFECTATION_CHOICES,
            sort_options=USER_SORT_OPTIONS,
            role_choices=User.Role.choices,
            status_choices=User.Status.choices,
            filters_summary=describe_user_filters(params),
            page_intro=f"{context['paginator'].count} utilisateur(s) trouvé(s).",
        )
        return context


class UserSuggestView(AdministratorRequiredMixin, View):
    """Propositions pour la barre de recherche (autocomplétion), en JSON.

    Les comptes dont le nom, le prénom ou l'email COMMENCE par le texte saisi
    passent en premier, puis ceux qui le contiennent seulement.
    """

    LIMIT = 8

    def get(self, request):
        query = request.GET.get("q", "").strip()
        if not query:
            return JsonResponse({"results": []})
        matches = filter_users({"q": query}).only(
            "first_name", "last_name", "email", "phone", "role", "business_role", "status",
        )[:50]
        last_word = query.split()[-1].lower()

        def rank(person):
            fields = (person.last_name, person.first_name, person.email)
            starts = any(field.lower().startswith(last_word) for field in fields)
            return (0 if starts else 1, person.last_name.lower(), person.first_name.lower())

        results = [
            {
                "name": f"{person.last_name} {person.first_name}",
                "email": person.email,
                "detail": person.get_business_role_display() if person.business_role else person.get_role_display(),
                "inactive": person.status != User.Status.ACTIVE,
                "url": reverse("users_teams:user_detail", args=[person.pk]),
            }
            for person in sorted(matches, key=rank)[: self.LIMIT]
        ]
        return JsonResponse({"results": results})


class UserExportView(AdministratorRequiredMixin, View):
    """Export de la liste filtrée des utilisateurs : CSV, Excel ou rapport PDF."""

    def get(self, request, fmt):
        if fmt not in exports.FORMATS:
            raise Http404("Format d'export inconnu.")
        users = filter_users(request.GET)
        rows = list(exports.user_rows(users))
        title = "Liste des utilisateurs"
        if fmt == "csv":
            content = exports.build_csv(exports.USER_HEADERS, rows)
        elif fmt == "xlsx":
            content = exports.build_xlsx("Utilisateurs", exports.USER_HEADERS, rows, exports.USER_WIDTHS,
                                         subtitle=f"Filtres : {describe_user_filters(request.GET)}")
        else:
            content = exports.build_pdf(title, lambda styles, width: self.pdf_body(users, rows, styles, width),
                                        subtitle=f"Filtres : {describe_user_filters(request.GET)}")
        return exports.attachment(content, fmt, "utilisateurs")

    @staticmethod
    def pdf_body(users, rows, styles, width):
        from reportlab.platypus import Spacer

        summary = [
            ("Utilisateurs", len(rows)),
            ("Actifs", users.filter(status=User.Status.ACTIVE).count()),
            ("Administrateurs", users.filter(role=User.Role.ADMIN).count()),
            ("Organisateurs", users.filter(business_role=User.BusinessRole.ORGANIZER).count()),
            ("Jamais connectés", users.filter(last_login__isnull=True).count()),
        ]
        ratios = [11, 9, 18, 9, 9, 9, 7, 9, 10, 9]
        widths = [width * r / sum(ratios) for r in ratios]
        return [exports.summary_boxes(summary, width, styles), Spacer(1, 12),
                exports.data_table(exports.USER_HEADERS, rows, widths, styles,
                                   empty="Aucun utilisateur ne correspond à ces critères.")]


class UserReportView(UserContextMixin, View):
    """Fiche PDF d'un utilisateur : identité, affectations et historique du compte."""

    def get(self, request, pk):
        from reportlab.platypus import Paragraph, Spacer

        person = get_object_or_404(User, pk=pk)
        assignments = person.event_assignments.select_related("event").order_by("event__start_date")
        activity = AccountActivity.objects.filter(target=person).select_related("actor")[:15]

        def body(styles, width):
            identity = [
                ["Nom complet", person.get_full_name()], ["Email", person.email],
                ["Téléphone", person.phone or "—"], ["Rôle", person.get_role_display()],
                ["Rôle métier", person.get_business_role_display() if person.business_role else "—"],
                ["Statut", person.get_status_display()], ["Créé le", person.created_at],
                ["Dernière connexion", person.last_login or "Jamais"],
            ]
            return [
                Paragraph("Informations du compte", styles["h2"]),
                exports.data_table(["Champ", "Valeur"], identity, [width * .3, width * .7], styles),
                Paragraph(f"Affectations aux événements ({assignments.count()})", styles["h2"]),
                exports.data_table(
                    ["Événement", "Début", "Permissions", "Tâche", "Statut"],
                    [[a.event.title, a.event.start_date, a.get_permissions_display(),
                      a.task or "—", a.get_status_display()] for a in assignments],
                    [width * r for r in (.3, .17, .18, .23, .12)], styles,
                    empty="Aucune affectation."),
                Paragraph("Historique récent du compte", styles["h2"]),
                exports.data_table(
                    ["Date", "Action", "Par", "Détails"],
                    [[e.created_at, e.get_action_display(), e.actor.get_full_name() if e.actor else "—",
                      e.details or "—"] for e in activity],
                    [width * r for r in (.18, .2, .2, .42)], styles, empty="Aucune opération enregistrée."),
                Spacer(1, 6),
            ]

        content = exports.build_pdf(f"Fiche utilisateur — {person.get_full_name()}", body, landscape_mode=False)
        return exports.attachment(content, "pdf", f"fiche-utilisateur-{person.pk}")


class UserDetailView(UserContextMixin, DetailView):
    template_name = "users_teams/user_detail.html"
    context_object_name = "managed_user"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(page_title=str(self.object), pk=self.object.pk)
        return context


class UserCreateView(UserContextMixin, SuccessMessageMixin, CreateView):
    form_class = UserCreateForm
    template_name = "users_teams/user_form.html"
    page_title = "Nouvel utilisateur"
    success_message = "L’utilisateur « %(first_name)s %(last_name)s » a été créé."

    PRESET_TITLES = {
        User.Role.PARTICIPANT: "Nouveau compte participant",
        User.Role.ADMIN: "Nouveau compte administrateur",
    }

    def get_initial(self):
        """Préremplit le rôle depuis les cartes du tableau de bord (?role=…&business_role=…)."""
        initial = super().get_initial()
        role = self.request.GET.get("role", "")
        if role in User.Role.values:
            initial["role"] = role
        business_role = self.request.GET.get("business_role", "")
        if business_role in User.BusinessRole.values:
            initial["business_role"] = business_role
        return initial

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        role = self.request.GET.get("role", "")
        if role in self.PRESET_TITLES:
            context["page_title"] = self.PRESET_TITLES[role]
        return context

    def get_success_url(self):
        return reverse("users_teams:user_detail", args=[self.object.pk])


class UserUpdateView(UserContextMixin, SuccessMessageMixin, UpdateView):
    form_class = UserUpdateForm
    template_name = "users_teams/user_form.html"
    context_object_name = "managed_user"
    success_message = "L’utilisateur « %(first_name)s %(last_name)s » a été modifié."

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = f"Modifier {self.object}"
        return context

    def form_valid(self, form):
        # Un administrateur ne peut pas retirer ses propres droits ni se désactiver.
        if self.object.pk == self.request.user.pk and (
            form.cleaned_data["role"] != User.Role.ADMIN
            or form.cleaned_data["status"] != User.Status.ACTIVE
        ):
            form.add_error(None, "Vous ne pouvez pas retirer votre propre rôle d’administrateur ni désactiver votre compte.")
            return self.form_invalid(form)
        before = services.snapshot(User.objects.get(pk=self.object.pk))
        response = super().form_valid(form)
        services.log_account_changes(before, self.object, self.request.user)
        return response

    def get_success_url(self):
        return reverse("users_teams:user_detail", args=[self.object.pk])


class UserDeleteView(UserContextMixin, DeleteView):
    template_name = "users_teams/user_confirm_delete.html"
    context_object_name = "managed_user"
    success_url = reverse_lazy("users_teams:user_list")

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context["page_title"] = "Supprimer un utilisateur"
        return context

    def form_valid(self, form):
        if self.object.pk == self.request.user.pk:
            messages.error(self.request, "Vous ne pouvez pas supprimer votre propre compte.")
            return redirect("users_teams:user_detail", pk=self.object.pk)
        name = str(self.object)
        services.log_activity(AccountActivity.Action.DELETED, self.object, self.request.user)
        if self.object.profile_picture:
            self.object.profile_picture.delete(save=False)
        response = super().form_valid(form)
        messages.success(self.request, f"L’utilisateur « {name} » a été supprimé.")
        return response


# --- Préférences (tout membre de l'équipe) ---------------------------------


class PreferencesMixin(ManagementAccessRequiredMixin):
    page_title = ""
    page_intro = ""

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(module=MODULE, page_title=self.page_title, page_intro=self.page_intro)
        return context


class ProfileView(PreferencesMixin, SuccessMessageMixin, UpdateView):
    """Mon profil : informations personnelles de l'utilisateur connecté."""

    form_class = ProfileForm
    template_name = "users_teams/profile.html"
    page_title = "Mon profil"
    page_intro = "Vos informations personnelles. Le rôle et l’email sont gérés par un administrateur."
    success_message = "Votre profil a été mis à jour."
    success_url = reverse_lazy("users_teams:profile")

    def get_object(self, queryset=None):
        return self.request.user

    def form_valid(self, form):
        response = super().form_valid(form)
        services.log_activity(AccountActivity.Action.PROFILE_UPDATED, self.object, self.request.user)
        return response


class SettingsView(PreferencesMixin, SuccessMessageMixin, auth_views.PasswordChangeView):
    """Paramètres : sécurité du compte (mot de passe)."""

    form_class = PasswordSettingsForm
    template_name = "users_teams/settings.html"
    page_title = "Paramètres"
    page_intro = "Sécurité de votre compte."
    success_message = "Votre mot de passe a été modifié."
    success_url = reverse_lazy("users_teams:settings")


# --- Organisateurs d'événements --------------------------------------------


class OrganizersView(ManagementAccessRequiredMixin, ListView):
    """Directeurs et organisateurs, avec leurs affectations aux événements.

    Les affectations s'affichent dès que le Module 2 (Events & Program)
    fournit le modèle Événement ; aucun compte n'est créé ici.
    """

    template_name = "users_teams/organizers.html"
    context_object_name = "members"

    def get_queryset(self):
        queryset = User.objects.filter(
            business_role__in=(
                User.BusinessRole.DIRECTOR,
                User.BusinessRole.ORGANIZER,
            )
        ).order_by("business_role", "last_name", "first_name")
        business_role = self.request.GET.get("business_role", "")
        if business_role in (User.BusinessRole.DIRECTOR, User.BusinessRole.ORGANIZER):
            queryset = queryset.filter(business_role=business_role)
        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        assignments = services.event_assignments()
        context.update(
            module=MODULE,
            page_title="Organisateurs d’événements",
            page_intro="Directeurs et organisateurs, et leurs affectations aux événements.",
            rows=[{"user": m, "events": (assignments or {}).get(m.pk, [])} for m in context["members"]],
            events_available=assignments is not None,
            selected_business_role=self.request.GET.get("business_role", ""),
            business_role_choices=[
                choice
                for choice in User.BusinessRole.choices
                if choice[0]
                in (User.BusinessRole.DIRECTOR, User.BusinessRole.ORGANIZER)
            ],
            counts={
                "directors": User.objects.filter(business_role=User.BusinessRole.DIRECTOR).count(),
                "organizers": User.objects.filter(business_role=User.BusinessRole.ORGANIZER).count(),
            },
        )
        return context


# --- Affectation des organisateurs aux événements (Event Organizer) ---------
#
# Administrateur et directeur : CRUD complet.
# Organisateur : consultation de ses propres affectations uniquement.


class AssignmentManagerRequiredMixin(ManagementAccessRequiredMixin):
    def test_func(self):
        return can_manage_assignments(self.request.user)


class AssignmentContextMixin:
    page_title = ""

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context.update(module=MODULE, page_title=self.page_title)
        return context


def assignment_list_url(event_id=None):
    url = reverse("users_teams:assignment_list")
    return f"{url}?event={event_id}" if event_id else url


class EventOrganizerListView(AssignmentContextMixin, ManagementAccessRequiredMixin, PageSizeMixin, ListView):
    template_name = "users_teams/assignments/list.html"
    context_object_name = "assignments"
    page_title = "Affectations des organisateurs"

    def get_queryset(self):
        return filter_assignments(self.request.GET, self.request.user)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        params = self.request.GET
        selected_event = None
        if params.get("event", "").isdecimal():
            selected_event = assignable_events().model.objects.filter(pk=int(params["event"])).first()
        visible = EventOrganizer.objects.all()
        if not can_manage_assignments(self.request.user):
            visible = visible.filter(user=self.request.user)
        filter_keys = ("q", "event", "status", "permissions", *ASSIGNMENT_ADVANCED_KEYS)
        context.update(
            can_manage=can_manage_assignments(self.request.user),
            events=assignable_events(),
            organizers=User.objects.filter(pk__in=visible.values("user")).order_by("last_name", "first_name"),
            selected_event=selected_event,
            filters={key: params.get(key, "") for key in filter_keys},
            any_filter=any(params.get(key) for key in filter_keys),
            advanced_active=any(params.get(key) for key in ASSIGNMENT_ADVANCED_KEYS),
            sort=assignment_sort(params),
            sort_options=ASSIGNMENT_SORT_OPTIONS,
            status_choices=EventOrganizer.Status.choices,
            permission_choices=EventOrganizer.Permission.choices,
            task_status_choices=EventOrganizer.TaskStatus.choices,
            stats={
                "total": visible.count(),
                "active": visible.filter(status=EventOrganizer.Status.ACTIVE).count(),
                "events": visible.values("event").distinct().count(),
                "organizers": visible.values("user").distinct().count(),
            },
            page_intro=f"{context['paginator'].count} affectation(s) trouvée(s).",
        )
        return context


class EventOrganizerExportView(ManagementAccessRequiredMixin, View):
    """Export des affectations filtrées (CSV, Excel) et rapport PDF des organisateurs.

    Filtré sur un événement (?event=), le PDF devient le « Rapport des
    organisateurs de l'événement ». Un organisateur n'exporte que ses affectations.
    """

    def get(self, request, fmt):
        if fmt not in exports.FORMATS:
            raise Http404("Format d'export inconnu.")
        assignments = filter_assignments(request.GET, request.user)
        rows = list(exports.assignment_rows(assignments))
        event = None
        if request.GET.get("event", "").isdecimal():
            event = assignable_events().model.objects.filter(pk=int(request.GET["event"])).first()
        if fmt == "csv":
            content = exports.build_csv(exports.ASSIGNMENT_HEADERS, rows)
        elif fmt == "xlsx":
            content = exports.build_xlsx("Affectations", exports.ASSIGNMENT_HEADERS, rows, exports.ASSIGNMENT_WIDTHS)
        else:
            title = f"Rapport des organisateurs — {event.title}" if event else "Rapport des affectations des organisateurs"
            content = exports.build_pdf(title, lambda styles, width: self.pdf_body(event, assignments, styles, width))
        basename = f"organisateurs-evenement-{event.pk}" if event else "affectations"
        return exports.attachment(content, fmt, basename)

    @staticmethod
    def pdf_body(event, assignments, styles, width):
        from reportlab.platypus import Paragraph, Spacer

        story = []
        if event:
            story.append(Paragraph(
                f"<b>Événement :</b> {exports._esc(event.title)} &nbsp;·&nbsp; "
                f"<b>Dates :</b> {exports._esc(event.start_date)} au {exports._esc(event.end_date)} &nbsp;·&nbsp; "
                f"<b>Lieu :</b> {exports._esc(event.location)}", styles["body"]))
            story.append(Spacer(1, 8))
        with_task = assignments.exclude(task="")
        story += [
            exports.summary_boxes([
                ("Affectations", assignments.count()),
                ("Actives", assignments.filter(status=EventOrganizer.Status.ACTIVE).count()),
                ("Organisateurs", assignments.values("user").distinct().count()),
                ("Événements", assignments.values("event").distinct().count()),
                ("Tâches terminées", f"{with_task.filter(task_status=EventOrganizer.TaskStatus.DONE).count()}/{with_task.count()}"),
            ], width, styles),
            Spacer(1, 12),
        ]
        headers = ["Organisateur", "Email", "Événement", "Début", "Permissions", "Tâche", "Avancement", "Statut", "Affecté le"]
        rows = [[a.user.get_full_name(), a.user.email, a.event.title, a.event.start_date, a.get_permissions_display(),
                 a.task or "—", a.get_task_status_display() if a.task else "—", a.get_status_display(), a.assigned_at]
                for a in assignments]
        ratios = [12, 16, 15, 10, 11, 13, 10, 7, 10]
        story.append(exports.data_table(headers, rows, [width * r / sum(ratios) for r in ratios], styles,
                                        empty="Aucune affectation ne correspond à ces critères."))
        return story


class EventOrganizerAssignView(AssignmentContextMixin, AssignmentManagerRequiredMixin, FormView):
    template_name = "users_teams/assignments/assign.html"
    form_class = EventOrganizerAssignForm
    page_title = "Affecter des organisateurs"

    def get_initial(self):
        initial = super().get_initial()
        if self.request.GET.get("event", "").isdecimal():
            initial["event"] = int(self.request.GET["event"])
        return initial

    def form_valid(self, form):
        event = form.cleaned_data["event"]
        new = form.cleaned_data["new_organizers"]
        EventOrganizer.objects.bulk_create([
            EventOrganizer(
                user=organizer, event=event, assigned_by=self.request.user,
                permissions=form.cleaned_data["permissions"], task=form.cleaned_data["task"],
            )
            for organizer in new
        ])
        messages.success(self.request, f"{len(new)} organisateur(s) affecté(s) à « {event} ».")
        if form.already_assigned:
            names = ", ".join(str(u) for u in form.already_assigned)
            messages.warning(self.request, f"Déjà affecté(s), ignoré(s) : {names}.")
        return redirect(assignment_list_url(event.pk))


class EventOrganizerUpdateView(AssignmentContextMixin, AssignmentManagerRequiredMixin, SuccessMessageMixin, UpdateView):
    model = EventOrganizer
    form_class = EventOrganizerUpdateForm
    template_name = "users_teams/assignments/update.html"
    context_object_name = "assignment"
    page_title = "Modifier l’affectation"
    success_message = "L’affectation a été modifiée."

    def get_success_url(self):
        return assignment_list_url(self.object.event_id)


class EventOrganizerDeleteView(AssignmentContextMixin, AssignmentManagerRequiredMixin, DeleteView):
    model = EventOrganizer
    template_name = "users_teams/assignments/confirm_delete.html"
    context_object_name = "assignment"
    page_title = "Retirer un organisateur"

    def get_success_url(self):
        return assignment_list_url(self.object.event_id)

    def form_valid(self, form):
        label = str(self.object.user)
        response = super().form_valid(form)
        messages.success(self.request, f"{label} a été retiré(e) de l’événement.")
        return response
