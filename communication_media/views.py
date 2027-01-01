from django.contrib import messages
from django.db.models import Case, Count, F, IntegerField, Q, Value, When
from django.db.models.functions import Lower
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.views.generic import CreateView, DeleteView, DetailView, ListView, UpdateView

from core.placeholders import render_crud_placeholder
from events_program.models import Event

from . import ai, campaign as studio, impact, pause, press_conference, publishing, pulse
from .entities import MODULE
from .forms import CommunicationForm, MediaContactForm, MediaForm, PressKitForm, PublicationForm
from .models import (
    Campaign,
    CampaignItem,
    Communication,
    Delivery,
    EventPause,
    ImpactAlert,
    JournalistQuestion,
    Media,
    MediaContact,
    PressKit,
    Publication,
)


def module_home(request):
    """Accueil du module, avec les compteurs réels de chaque entité."""
    from core.registry import get_modules

    module = next(m for m in get_modules() if m["app_name"] == MODULE["app_name"])
    cards = [
        ("communication", "Communications", "Communiqués et contenus officiels.", Communication),
        ("media", "Médiathèque", "Images, affiches, vidéos et documents.", Media),
        ("press_kit", "Dossiers de presse", "Dossiers remis aux journalistes.", PressKit),
        ("media_contact", "Annuaire presse", "Journalistes et relais médias.", MediaContact),
        ("publication", "Publications", "Réseaux sociaux et site web.", Publication),
    ]
    return render(
        request,
        "communication_media/home.html",
        {
            "module": module,
            "page_title": MODULE["title"],
            "page_intro": MODULE["summary"],
            "open_alerts": ImpactAlert.objects.filter(status=ImpactAlert.Status.OPEN).count(),
            "paused_events": EventPause.objects.count(),
            "counts": {
                "communications": Communication.objects.count(),
                "drafts": Communication.objects.filter(status=Communication.Status.DRAFT).count(),
                "media": Media.objects.count(),
                "publications": Publication.objects.count(),
                "scheduled": Publication.objects.filter(status=Publication.Status.SCHEDULED).count(),
                "without_event": sum(
                    model.objects.filter(event__isnull=True).count()
                    for model in (Communication, Media, PressKit, Publication)
                ),
            },
            "event_rows": [
                {
                    "event": event,
                    "communications": event.n_communications,
                    "media": event.n_media,
                    "publications": event.n_publications,
                }
                for event in Event.objects.annotate(
                    n_communications=Count("communications", distinct=True),
                    n_media=Count("media_files", distinct=True),
                    n_publications=Count("publications", distinct=True),
                ).order_by("-start_date")[:6]
            ],
            "cards": [
                {
                    "title": title,
                    "text": text,
                    "count": model.objects.count(),
                    "list_url": reverse(f"communication_media:{prefix}_list"),
                    "create_url": reverse(f"communication_media:{prefix}_create"),
                }
                for prefix, title, text, model in cards
            ],
        },
    )


def crud_placeholder(request, entity, action, pk=None):
    return render_crud_placeholder(request, MODULE, entity, action, pk)


# --- Tri des listes ----------------------------------------------------------
#
# ``?tri=<clé>`` choisit l'ordre d'une liste. Il se combine avec le filtre
# ``?evenement=`` et la pagination (le lien de page conserve les paramètres).
# Une clé inconnue revient à l'ordre par défaut, la première option.


class SortedListMixin:
    sort_param = "tri"
    sort_options = ()  # ((clé, libellé, (ordre, ...)), ...)

    def get_sort_options(self):
        return self.sort_options

    def get_selected_sort(self):
        keys = [key for key, _label, _order in self.get_sort_options()]
        raw = self.request.GET.get(self.sort_param, "")
        return raw if raw in keys else keys[0]

    def sort_queryset(self, queryset):
        orders = {key: order for key, _label, order in self.get_sort_options()}
        return queryset.order_by(*orders[self.get_selected_sort()])

    def sort_context(self):
        options = self.get_sort_options()
        selected = self.get_selected_sort()
        return {
            "sort_param": self.sort_param,
            "sort_choices": [(key, label) for key, label, _order in options],
            "selected_sort": selected,
            "sort_is_default": selected == options[0][0],
        }


MEDIA_CONTACT_SORTS = (
    ("nom", "Nom (A → Z)", (Lower("name"), "pk")),
    ("nom_desc", "Nom (Z → A)", (Lower("name").desc(), "-pk")),
    (
        "organisation",
        "Organisation (A → Z)",
        # Les contacts sans organisation passent en fin de liste.
        (
            Case(When(organization="", then=Value(1)), default=Value(0), output_field=IntegerField()),
            Lower("organization"),
            Lower("name"),
            "pk",
        ),
    ),
    ("recents", "Ajoutés récemment", ("-created_at", "-pk")),
)

COMMUNICATION_SORTS = (
    ("recentes", "Créées récemment", ("-created_at", "-pk")),
    ("titre", "Titre (A → Z)", (Lower("title"), "pk")),
    ("publication", "Date de publication (la plus récente)", (F("publication_date").desc(nulls_last=True), "-pk")),
    ("publication_asc", "Date de publication (la plus proche)", (F("publication_date").asc(nulls_last=True), "pk")),
)

MEDIA_SORTS = (
    ("recents", "Téléversés récemment", ("-uploaded_at", "-pk")),
    ("nom", "Nom (A → Z)", (Lower("name"), "pk")),
    ("taille", "Taille (les plus lourds)", ("-size", "-pk")),
    ("type", "Type de média", ("media_type", Lower("name"), "pk")),
)

PRESS_KIT_SORTS = (
    ("recents", "Créés récemment", ("-created_at", "-pk")),
    ("titre", "Titre (A → Z)", (Lower("title"), "pk")),
    ("modification", "Modifiés récemment", ("-updated_at", "-pk")),
)

PUBLICATION_SORTS = (
    ("date_desc", "Date de programmation (la plus récente)", ("-publication_date", "-pk")),
    ("date_asc", "Date de programmation (la plus ancienne)", ("publication_date", "pk")),
    ("plateforme", "Plateforme (A → Z)", ("platform", "-publication_date", "-pk")),
    ("statut", "Statut (programmées d’abord)", (
        Case(
            When(status=Publication.Status.SCHEDULED, then=Value(0)),
            When(status=Publication.Status.DRAFT, then=Value(1)),
            When(status=Publication.Status.PUBLISHED, then=Value(2)),
            default=Value(3),
            output_field=IntegerField(),
        ),
        "publication_date",
        "pk",
    )),
)


# --- Annuaire presse (entité « Contact média ») -------------------------
#
# Le socle n'active encore aucune authentification (voir README) : ces
# vues suivent la même règle que le reste de FannFlow sur ``main``. Pour
# restreindre l'accès plus tard, ajouter un mixin d'accès à MediaContactMixin.

MEDIA_CONTACT_ENTITY = next(
    entity for entity in MODULE["entities"] if entity["slug"] == "media-contacts"
)
DIRECTORY_TITLE = "Annuaire presse"


class MediaContactMixin:
    model = MediaContact

    def get_context_data(self, **kwargs):
        kwargs.setdefault("module", MODULE)
        kwargs.setdefault("entity", MEDIA_CONTACT_ENTITY)
        kwargs.setdefault("directory_title", DIRECTORY_TITLE)
        return super().get_context_data(**kwargs)


class MediaContactListView(SortedListMixin, MediaContactMixin, ListView):
    template_name = "communication_media/media_contacts/list.html"
    context_object_name = "contacts"
    paginate_by = 20
    sort_options = MEDIA_CONTACT_SORTS

    def get_queryset(self):
        return self.sort_queryset(super().get_queryset())

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            page_title=DIRECTORY_TITLE,
            page_intro="Journalistes, rédactions et relais médias de FannFlow.",
            **self.sort_context(),
            **kwargs,
        )


class MediaContactDetailView(MediaContactMixin, DetailView):
    template_name = "communication_media/media_contacts/detail.html"
    context_object_name = "contact"

    def get_context_data(self, **kwargs):
        return super().get_context_data(page_title=self.object.name, **kwargs)


class MediaContactCreateView(MediaContactMixin, CreateView):
    form_class = MediaContactForm
    template_name = "communication_media/media_contacts/form.html"

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            page_title="Ajouter un contact",
            page_intro="Les champs marqués d’un astérisque sont obligatoires.",
            cancel_url=reverse("communication_media:media_contact_list"),
            **kwargs,
        )

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, f"Le contact « {self.object.name} » a été ajouté.")
        return response


class MediaContactUpdateView(MediaContactMixin, UpdateView):
    form_class = MediaContactForm
    template_name = "communication_media/media_contacts/form.html"
    context_object_name = "contact"

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            page_title=f"Modifier « {self.object.name} »",
            page_intro="Les champs marqués d’un astérisque sont obligatoires.",
            cancel_url=self.object.get_absolute_url(),
            **kwargs,
        )

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, f"Le contact « {self.object.name} » a été modifié.")
        return response


class MediaContactDeleteView(MediaContactMixin, DeleteView):
    template_name = "communication_media/media_contacts/confirm_delete.html"
    context_object_name = "contact"
    success_url = reverse_lazy("communication_media:media_contact_list")

    def get_context_data(self, **kwargs):
        return super().get_context_data(page_title="Supprimer le contact", **kwargs)

    def form_valid(self, form):
        name = self.object.name
        response = super().form_valid(form)
        messages.success(self.request, f"Le contact « {name} » a été supprimé.")
        return response


# --- Communication, Média, Dossier de presse, Publication -----------------
#
# Les quatre CRUD partagent la même mécanique : seule la description de
# l'entité (``EntityCrud``) change. L'accès est contrôlé par le middleware du
# socle (core.access) : visiteur → connexion, participant → 403.


class EntityCrud:
    """Description d'une entité du module pour ses cinq écrans."""

    def __init__(self, *, slug, model, form_class, url_prefix, template_dir,
                 list_title, list_intro, noun, feminine, add_label,
                 empty_title, empty_text, sort_options):
        self.slug = slug
        self.model = model
        self.form_class = form_class
        self.url_prefix = url_prefix
        self.template_dir = template_dir
        self.list_title = list_title
        self.list_intro = list_intro
        self.noun = noun  # « La communication », « Le média »…
        self.feminine = feminine
        self.add_label = add_label
        self.empty_title = empty_title
        self.empty_text = empty_text
        self.sort_options = sort_options
        self.entity = next(item for item in MODULE["entities"] if item["slug"] == slug)

    def url_name(self, action):
        return f"communication_media:{self.url_prefix}_{action}"

    def done(self, verb):
        return f"{verb}e" if self.feminine else verb

    def success_message(self, obj, verb):
        return f"{self.noun} « {label_of(obj)} » a été {self.done(verb)}."

    def pronoun(self):
        """« la » ou « le », pour « Retirez-la » / « Retirez-le »."""
        return "la" if self.feminine else "le"


def label_of(obj):
    return getattr(obj, "title", None) or getattr(obj, "name", None) or str(obj)


class EntityCrudMixin:
    crud = None

    @property
    def model(self):
        return self.crud.model

    def get_context_data(self, **kwargs):
        crud = self.crud
        kwargs.setdefault("module", MODULE)
        kwargs.setdefault("entity", crud.entity)
        kwargs.setdefault("crud", crud)
        kwargs.setdefault("list_url", reverse(crud.url_name("list")))
        kwargs.setdefault("create_url", reverse(crud.url_name("create")))
        return super().get_context_data(**kwargs)


class EntityListView(SortedListMixin, EntityCrudMixin, ListView):
    """Liste paginée, filtrable par événement (``?evenement=<id>``) et
    triable (``?tri=<clé>``, options de ``crud.sort_options``).

    Un identifiant d'événement inconnu ou mal formé renvoie une 404.
    """

    context_object_name = "items"
    paginate_by = 20
    related = ("event",)

    def get_template_names(self):
        return [f"communication_media/{self.crud.template_dir}/list.html"]

    def get_selected_event(self):
        if not hasattr(self, "_selected_event"):
            raw = self.request.GET.get("evenement", "")
            if not raw:
                self._selected_event = None
            elif not raw.isdigit():
                raise Http404("Événement introuvable.")
            else:
                self._selected_event = get_object_or_404(Event, pk=int(raw))
        return self._selected_event

    def get_sort_options(self):
        return self.crud.sort_options

    def get_queryset(self):
        queryset = super().get_queryset().select_related(*self.related)
        if hasattr(self.model, "impact_alerts"):  # communications et publications
            queryset = queryset.select_related("event__communication_pause").annotate(
                n_alerts=Count("impact_alerts", filter=Q(impact_alerts__status=ImpactAlert.Status.OPEN))
            )
        event = self.get_selected_event()
        if event:
            queryset = queryset.filter(event=event)
        return self.sort_queryset(queryset)

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            page_title=self.crud.list_title,
            page_intro=self.crud.list_intro,
            selected_event=self.get_selected_event(),
            events=Event.objects.order_by("-start_date", "title"),
            **self.sort_context(),
            **kwargs,
        )


class EntityDetailView(EntityCrudMixin, DetailView):
    context_object_name = "item"

    def get_queryset(self):
        return super().get_queryset().select_related("event")

    def open_alerts(self):
        related = getattr(self.object, "impact_alerts", None)
        return list(related.filter(status=ImpactAlert.Status.OPEN)) if related is not None else []

    def sending(self):
        """Publication : état de l'envoi réel et lien suivi."""
        if not isinstance(self.object, Publication):
            return None
        link = getattr(self.object, "tracked_link", None)
        return {
            "delivery": Delivery.objects.filter(publication=self.object).first(),
            "refusal": publishing.refusal(self.object),
            "simulated": publishing.is_simulated(),
            "link": link and publishing.link_url(link, publishing.base_url(self.request)),
            "clicks": link.clicks.count() if link else 0,
        }

    def press_answers(self):
        """Dossier de presse : réponses préparées en conférence blanche."""
        if not isinstance(self.object, PressKit):
            return []
        return JournalistQuestion.objects.filter(
            communication__press_kits=self.object
        ).exclude(answer="")

    def get_template_names(self):
        return [f"communication_media/{self.crud.template_dir}/detail.html"]

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            page_title=label_of(self.object),
            update_url=reverse(self.crud.url_name("update"), args=[self.object.pk]),
            delete_url=reverse(self.crud.url_name("delete"), args=[self.object.pk]),
            open_alerts=self.open_alerts(),
            press_answers=self.press_answers(),
            sending=self.sending(),
            event_pause=pause.current_pause(getattr(self.object, "event", None)),
            **kwargs,
        )


class EntityFormMixin(EntityCrudMixin):
    template_name = "communication_media/shared/form.html"

    def get_form_class(self):
        return self.crud.form_class


class EntityCreateView(EntityFormMixin, CreateView):
    def get_context_data(self, **kwargs):
        return super().get_context_data(
            page_title=self.crud.add_label,
            page_intro="Les champs marqués d’un astérisque sont obligatoires.",
            breadcrumb_current="Ajout",
            cancel_url=reverse(self.crud.url_name("list")),
            **kwargs,
        )

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, self.crud.success_message(self.object, "ajouté"))
        return response


class EntityUpdateView(EntityFormMixin, UpdateView):
    context_object_name = "item"

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            page_title=f"Modifier « {label_of(self.object)} »",
            page_intro="Les champs marqués d’un astérisque sont obligatoires.",
            breadcrumb_current="Modification",
            cancel_url=self.object.get_absolute_url(),
            **kwargs,
        )

    def form_valid(self, form):
        response = super().form_valid(form)
        messages.success(self.request, self.crud.success_message(self.object, "modifié"))
        return response


class EntityDeleteView(EntityCrudMixin, DeleteView):
    """GET : page de confirmation (rien n'est supprimé). POST + CSRF : suppression.

    Règle métier : une communication ou un média inclus dans un dossier de
    presse ne peut pas être supprimé. Sans ce contrôle, Django le retirerait
    du dossier sans prévenir et le dossier remis aux journalistes deviendrait
    incomplet. Il faut d'abord le retirer du dossier (Modifier le dossier).
    """

    context_object_name = "item"
    template_name = "communication_media/shared/confirm_delete.html"

    def get_success_url(self):
        return reverse(self.crud.url_name("list"))

    def blocking_press_kits(self):
        """Dossiers de presse qui contiennent l'élément (vide si l'entité
        ne peut pas figurer dans un dossier)."""
        related = getattr(self.object, "press_kits", None)
        return list(related.order_by("title")) if related is not None else []

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            page_title=f"Supprimer {self.crud.noun.lower()}",
            breadcrumb_current="Suppression",
            item_label=label_of(self.object),
            blocking_kits=self.blocking_press_kits(),
            **kwargs,
        )

    def deletion_refusal(self, kits):
        titles = ", ".join(f"« {kit.title} »" for kit in kits)
        where = "les dossiers de presse" if len(kits) > 1 else "le dossier de presse"
        pronoun = self.crud.pronoun()
        return (
            f"Suppression refusée : {self.crud.noun.lower()} « {label_of(self.object)} » "
            f"figure dans {where} {titles}. Retirez-{pronoun} d’abord du dossier, "
            "puis recommencez."
        )

    def form_valid(self, form):
        kits = self.blocking_press_kits()
        if kits:
            messages.error(self.request, self.deletion_refusal(kits))
            return redirect(self.object)
        message = self.crud.success_message(self.object, "supprimé")
        response = super().form_valid(form)
        messages.success(self.request, message)
        return response


COMMUNICATION_CRUD = EntityCrud(
    slug="communications",
    model=Communication,
    form_class=CommunicationForm,
    url_prefix="communication",
    template_dir="communications",
    list_title="Communications",
    list_intro="Communiqués de presse, annonces et contenus officiels de FannFlow.",
    noun="La communication",
    feminine=True,
    add_label="Ajouter une communication",
    empty_title="Aucune communication",
    empty_text="Rédigez un premier communiqué ; il sera enregistré en brouillon.",
    sort_options=COMMUNICATION_SORTS,
)

MEDIA_CRUD = EntityCrud(
    slug="media",
    model=Media,
    form_class=MediaForm,
    url_prefix="media",
    template_dir="media_library",
    list_title="Médiathèque",
    list_intro="Images, affiches, vidéos et documents téléversés pour la communication.",
    noun="Le média",
    feminine=False,
    add_label="Ajouter un média",
    empty_title="La médiathèque est vide",
    empty_text="Téléversez une première image, affiche, vidéo ou un document.",
    sort_options=MEDIA_SORTS,
)

PRESS_KIT_CRUD = EntityCrud(
    slug="press-kits",
    model=PressKit,
    form_class=PressKitForm,
    url_prefix="press_kit",
    template_dir="press_kits",
    list_title="Dossiers de presse",
    list_intro="Dossiers remis aux journalistes et aux partenaires médias.",
    noun="Le dossier de presse",
    feminine=False,
    add_label="Ajouter un dossier de presse",
    empty_title="Aucun dossier de presse",
    empty_text="Créez un premier dossier à remettre aux journalistes.",
    sort_options=PRESS_KIT_SORTS,
)

PUBLICATION_CRUD = EntityCrud(
    slug="publications",
    model=Publication,
    form_class=PublicationForm,
    url_prefix="publication",
    template_dir="publications",
    list_title="Publications",
    list_intro="Publications prévues ou diffusées sur les réseaux sociaux et le site.",
    noun="La publication",
    feminine=True,
    add_label="Ajouter une publication",
    empty_title="Aucune publication",
    empty_text="Préparez une première publication pour les réseaux sociaux.",
    sort_options=PUBLICATION_SORTS,
)

ENTITY_CRUDS = (COMMUNICATION_CRUD, MEDIA_CRUD, PRESS_KIT_CRUD, PUBLICATION_CRUD)


class MediaListView(EntityListView):
    crud = MEDIA_CRUD
    related = ("event", "communication")


class MediaDetailView(EntityDetailView):
    crud = MEDIA_CRUD

    def get_queryset(self):
        return super().get_queryset().select_related("event", "communication")


def media_file(request, pk):
    """Sert le fichier d'un média enregistré sur le disque (MEDIA_ROOT).

    La vue appartient à l'espace de noms du module : elle bénéficie donc du
    contrôle d'accès du back-office, contrairement à l'URL /media/ brute.
    """
    media = get_object_or_404(Media, pk=pk)
    if not media.file or not media.file.storage.exists(media.file.name):
        raise Http404("Le fichier de ce média est introuvable sur le serveur.")
    inline = media.is_image or media.is_video or media.is_pdf
    return FileResponse(
        media.file.open("rb"),
        as_attachment=not inline,
        filename=media.original_filename or None,
    )


# --- Annulation d'une publication programmée ---------------------------------


@require_POST
def publication_cancel(request, pk):
    """Bouton « Annuler la publication » de la fiche (POST + CSRF).

    Règle : seule une publication « Programmée » passe en « Annulée ».
    Une publication déjà « Publiée » est en ligne : l'annulation est refusée.
    """
    publication = get_object_or_404(Publication, pk=pk)
    refusal = publication.cancellation_refusal()
    if refusal:
        messages.error(request, refusal)
    else:
        publication.status = Publication.Status.CANCELLED
        publication.save(update_fields=["status", "updated_at"])
        when = timezone.localtime(publication.publication_date)
        messages.success(
            request,
            f"La publication {publication.get_platform_display()} prévue le "
            f"{when:%d/%m/%Y à %H:%M} a été annulée : elle ne sera pas diffusée.",
        )
    return redirect(publication)


# --- Archivage d'une communication publiée -----------------------------------


@require_POST
def communication_archive(request, pk):
    """Bouton « Archiver » de la fiche : seule une communication publiée
    passe en « Archivé ». Les autres statuts sont refusés."""
    communication = get_object_or_404(Communication, pk=pk)
    if not communication.can_be_archived:
        messages.error(request, Communication.ONLY_PUBLISHED_CAN_BE_ARCHIVED)
    else:
        communication.status = Communication.Status.ARCHIVED
        communication.save(update_fields=["status", "updated_at"])
        messages.success(request, f"La communication « {communication.title} » a été archivée.")
    return redirect(communication)


# --- Duplication d'une publication -------------------------------------------


@require_POST
def publication_duplicate(request, pk):
    """Bouton « Dupliquer » : crée une copie pour réutiliser le texte sur une
    autre plateforme ou à une autre date.

    Règle : la copie est toujours un brouillon. Elle n'est donc jamais
    diffusée deux fois par erreur et n'occupe aucun créneau.
    """
    original = get_object_or_404(Publication, pk=pk)
    copy = Publication.objects.create(
        platform=original.platform,
        event=original.event,
        content=original.content,
        publication_date=original.publication_date,
        status=Publication.Status.DRAFT,
        is_rectification=original.is_rectification,
    )
    messages.success(
        request,
        "Copie créée en brouillon : changez la plateforme ou la date, puis enregistrez.",
    )
    return redirect("communication_media:publication_update", pk=copy.pk)


# --- Suivi des événements : Effet Domino et Bouton Pause -----------------------


def follow_up(request):
    """Tous les événements suivis, ceux qui demandent une action en premier."""
    open_alert = Q(communication_changes__alerts__status=ImpactAlert.Status.OPEN)
    events = (
        Event.objects.select_related("communication_pause")
        .annotate(n_alerts=Count("communication_changes__alerts", filter=open_alert, distinct=True))
        .order_by("-n_alerts", "-start_date")
    )
    return render(
        request,
        "communication_media/follow_up/list.html",
        {"module": MODULE, "page_title": "Suivi des événements", "events": events},
    )


def event_follow_up(request, pk):
    event = get_object_or_404(Event.objects.select_related("communication_pause"), pk=pk)
    alerts = ImpactAlert.objects.filter(change__event=event).select_related(
        "change", "communication", "publication"
    )
    changes = [
        {
            "label": change.get_field_display(),
            "old": impact.display_value(change.field, impact.parse_value(change.field, change.old_value)),
            "new": impact.display_value(change.field, impact.parse_value(change.field, change.new_value)),
            "date": change.created_at,
        }
        for change in event.communication_changes.all()[:10]
    ]
    return render(
        request,
        "communication_media/follow_up/detail.html",
        {
            "module": MODULE,
            "page_title": event.title,
            "event": event,
            "pause": getattr(event, "communication_pause", None),
            "event_is_cancelled": event.status == Event.Status.CANCELLED,
            "changes": changes,
            "alerts": alerts.filter(status=ImpactAlert.Status.OPEN),
            "settled": alerts.exclude(status=ImpactAlert.Status.OPEN).order_by("-resolved_at")[:10],
            "scheduled": event.publications.filter(status=Publication.Status.SCHEDULED).count(),
            "ai_ready": ai.is_configured(),
        },
    )


def _back_to_event(pk):
    return redirect("communication_media:event_follow_up", pk=pk)


@require_POST
def event_analyse(request, pk):
    event = get_object_or_404(Event, pk=pk)
    if not ai.is_configured():
        messages.warning(
            request,
            "Aucune clé IA n’est configurée. L’analyse locale (dates, lieu, prix, titre) est déjà faite.",
        )
        return _back_to_event(pk)
    try:
        added = impact.analyse_with_ai(event)
    except impact.ActionRefused as refusal:
        messages.error(request, str(refusal))
        return _back_to_event(pk)
    if added is None:
        messages.warning(request, "L’IA n’a pas répondu. Les alertes de l’analyse locale restent valables.")
    elif added:
        messages.success(request, f"L’IA a trouvé {added} passage{'s' if added > 1 else ''} de plus à vérifier.")
    else:
        messages.success(request, "L’IA n’a trouvé aucun autre passage périmé.")
    return _back_to_event(pk)


@require_POST
def event_pause(request, pk):
    event = get_object_or_404(Event, pk=pk)
    try:
        pause.pause_event(event, request.POST.get("reason", ""))
    except impact.ActionRefused as refusal:
        messages.error(request, str(refusal))
    else:
        messages.success(request, f"La communication de « {event.title} » est en pause.")
    return _back_to_event(pk)


@require_POST
def event_resume(request, pk):
    event = get_object_or_404(Event, pk=pk)
    try:
        late = pause.resume_event(event)
    except impact.ActionRefused as refusal:
        messages.error(request, str(refusal))
        return _back_to_event(pk)
    text = f"La communication de « {event.title} » reprend."
    if late:
        plural = "s" if late > 1 else ""
        text += (
            f" {late} publication{plural} dont la date est passée pendant la pause "
            f"{'sont repassées' if late > 1 else 'est repassée'} en brouillon."
        )
    messages.success(request, text)
    return _back_to_event(pk)


def _get_alert(pk):
    return get_object_or_404(
        ImpactAlert.objects.select_related("change__event", "communication", "publication"), pk=pk
    )


@require_POST
def alert_apply(request, pk):
    alert = _get_alert(pk)
    try:
        impact.apply_correction(alert)
    except impact.ActionRefused as refusal:
        messages.error(request, str(refusal))
    else:
        messages.success(request, f"« {alert.old_text} » a été remplacé par « {alert.new_text} ».")
    return _back_to_event(alert.change.event_id)


@require_POST
def alert_confirm(request, pk):
    alert = _get_alert(pk)
    try:
        impact.confirm_passage(alert, request.POST.get("note", ""))
    except impact.ActionRefused as refusal:
        messages.error(request, str(refusal))
    else:
        messages.success(request, f"« {alert.old_text} » est noté comme correct.")
    return _back_to_event(alert.change.event_id)


@require_POST
def alert_rectify(request, pk):
    alert = _get_alert(pk)
    try:
        draft = impact.prepare_rectification(alert)
    except impact.ActionRefused as refusal:
        messages.error(request, str(refusal))
        return _back_to_event(alert.change.event_id)
    messages.success(request, "Rectificatif créé en brouillon : relisez-le, puis publiez-le.")
    return redirect(draft)


# --- Conférence Blanche ---------------------------------------------------------


def conference(request, pk):
    communication = get_object_or_404(Communication.objects.select_related("event"), pk=pk)
    questions = list(communication.questions.all())
    return render(
        request,
        "communication_media/communications/conference.html",
        {
            "module": MODULE,
            "crud": COMMUNICATION_CRUD,
            "list_url": reverse("communication_media:communication_list"),
            "page_title": "Conférence blanche",
            "item": communication,
            "questions": questions,
            "answered": sum(1 for question in questions if question.answer),
            "waiting": sum(1 for question in questions if question.is_critical and not question.answer),
            "answer_min": JournalistQuestion.ANSWER_MIN_LENGTH,
        },
    )


@require_POST
def conference_hold(request, pk):
    communication = get_object_or_404(Communication.objects.select_related("event"), pk=pk)
    try:
        by_ai = press_conference.hold(communication)
    except impact.ActionRefused as refusal:
        messages.error(request, str(refusal))
        return redirect(communication)
    messages.success(
        request,
        "Les journalistes de l’IA ont posé leurs questions."
        if by_ai
        else "Questions préparées par l’analyse locale (sans IA).",
    )
    return redirect("communication_media:conference", pk=pk)


@require_POST
def question_answer(request, pk):
    question = get_object_or_404(JournalistQuestion.objects.select_related("communication"), pk=pk)
    try:
        press_conference.answer(question, request.POST.get("answer", ""))
    except impact.ActionRefused as refusal:
        messages.error(request, str(refusal))
    else:
        messages.success(request, "Réponse enregistrée.")
    return redirect("communication_media:conference", pk=question.communication_id)


# --- Publication réelle ------------------------------------------------------------


@require_POST
def publication_send(request, pk):
    publication = get_object_or_404(Publication.objects.select_related("event"), pk=pk)
    try:
        delivery = publishing.publish_now(publication, publishing.base_url(request))
    except impact.ActionRefused as refusal:
        messages.error(request, str(refusal))
        return redirect(publication)
    if delivery.status == Delivery.Status.SENT:
        messages.success(
            request,
            "Simulation : aucun message n’est réellement parti (bot Telegram non configuré)."
            if delivery.simulated
            else "Publication envoyée sur Telegram.",
        )
    elif delivery.status == Delivery.Status.UNCERTAIN:
        messages.warning(request, f"{delivery.error} Vérifiez le canal avant de renvoyer.")
    else:
        messages.error(request, delivery.error)
    return redirect(publication)


@require_POST
def publication_settle(request, pk):
    delivery = get_object_or_404(Delivery.objects.select_related("publication"), publication_id=pk)
    arrived = request.POST.get("arrived") == "oui"
    try:
        publishing.settle(delivery, arrived)
    except impact.ActionRefused as refusal:
        messages.error(request, str(refusal))
    else:
        messages.success(
            request, "Envoi confirmé." if arrived else "C’est noté : vous pouvez renvoyer la publication."
        )
    return redirect(delivery.publication)


def publication_qr(request, pk):
    """QR code du lien suivi, à imprimer sur une affiche."""
    import qrcode
    from qrcode.image.svg import SvgPathImage

    publication = get_object_or_404(Publication, pk=pk)
    url = publishing.link_url(publishing.link_for(publication), publishing.base_url(request))
    image = qrcode.make(url, image_factory=SvgPathImage, box_size=12, border=2)
    return HttpResponse(image.to_string(), content_type="image/svg+xml")


# --- Studio de campagne ----------------------------------------------------------------


def campaign_list(request):
    events = [
        {"event": event, "refusal": studio.start_refusal(event)}
        for event in Event.objects.filter(end_date__gte=timezone.now()).order_by("start_date")
    ]
    return render(
        request,
        "communication_media/campaigns/list.html",
        {
            "module": MODULE,
            "page_title": "Studio de campagne",
            "events": events,
            "campaigns": Campaign.objects.select_related("event").annotate(
                n_approved=Count("items", filter=Q(items__status=CampaignItem.Status.APPROVED)),
                n_items=Count("items"),
            )[:20],
            "ai_ready": ai.is_configured(),
        },
    )


@require_POST
def campaign_create(request):
    raw = request.POST.get("event", "")
    event = get_object_or_404(Event, pk=int(raw) if raw.isdigit() else 0)
    unfinished = event.campaigns.exclude(step=Campaign.Step.DONE).first()
    if unfinished:
        return redirect(unfinished)
    try:
        return redirect(studio.start(event))
    except impact.ActionRefused as refusal:
        messages.error(request, str(refusal))
        return redirect("communication_media:campaign_list")


def campaign_detail(request, pk):
    campaign = get_object_or_404(Campaign.objects.select_related("event"), pk=pk)
    steps = [step for step in Campaign.Step if step != Campaign.Step.DONE]
    position = steps.index(campaign.step) if campaign.step in steps else len(steps)
    items = list(campaign.items.select_related("communication", "publication"))
    return render(
        request,
        "communication_media/campaigns/detail.html",
        {
            "module": MODULE,
            "page_title": f"Campagne : {campaign.event.title}",
            "campaign": campaign,
            "is_done": campaign.step == Campaign.Step.DONE,
            "agents": [
                {
                    "label": step.label,
                    "message": campaign.journal[index]["message"] if index < len(campaign.journal) else "",
                    "state": "done" if index < position else "current" if index == position else "waiting",
                }
                for index, step in enumerate(steps)
            ],
            "groups": [
                ("Communiqués de presse", [item for item in items if item.is_press_release]),
                ("Publications", [item for item in items if not item.is_press_release]),
            ],
            "blocked": sum(1 for item in items if item.issues and item.status == CampaignItem.Status.PROPOSED),
            "approved": sum(1 for item in items if item.status == CampaignItem.Status.APPROVED),
            "total": len(items),
            "sheet": {
                "Dates": studio.facts.write_period(campaign.event),
                "Lieu": campaign.event.location,
                "Billet Standard": impact.price_text(campaign.event.ticket_price),
                "Billet VIP": impact.price_text(campaign.event.vip_ticket_price),
            }.items(),
        },
    )


@require_POST
def campaign_step(request, pk):
    """Un agent travaille ; la page appelle cette adresse étape par étape."""
    campaign = get_object_or_404(Campaign.objects.select_related("event"), pk=pk)
    try:
        message = studio.advance(campaign)
    except impact.ActionRefused as refusal:
        if "application/json" not in request.headers.get("Accept", ""):
            messages.error(request, str(refusal))
            return redirect(campaign)
        return JsonResponse({"error": str(refusal)}, status=409)
    if "application/json" not in request.headers.get("Accept", ""):
        return redirect(campaign)  # sans JavaScript : bouton « Étape suivante »
    return JsonResponse({"message": message, "done": campaign.step == Campaign.Step.DONE})


def _campaign_item(pk):
    return get_object_or_404(CampaignItem.objects.select_related("campaign__event"), pk=pk)


def _back_to_item(item):
    return redirect(f"{item.campaign.get_absolute_url()}#texte-{item.pk}")


@require_POST
def campaign_item_approve(request, pk):
    item = _campaign_item(pk)
    try:
        result = studio.approve(item)
    except impact.ActionRefused as refusal:
        messages.error(request, f"{item.label} : {refusal}")
        return _back_to_item(item)
    if result is None:
        item.refresh_from_db()
        messages.error(request, f"{item.label} : approbation refusée. {' ; '.join(item.issues)}.")
    elif isinstance(result, Publication):
        when = timezone.localtime(result.publication_date)
        messages.success(request, f"{item.label} : publication programmée le {when:%d/%m/%Y à %H:%M}.")
    else:
        messages.success(request, f"{item.label} : communication validée et ajoutée au module.")
    return _back_to_item(item)


@require_POST
def campaign_item_reject(request, pk):
    item = _campaign_item(pk)
    try:
        studio.reject(item)
    except impact.ActionRefused as refusal:
        messages.error(request, str(refusal))
    return _back_to_item(item)


@require_POST
def campaign_item_edit(request, pk):
    item = _campaign_item(pk)
    try:
        studio.edit(item, request.POST.get("title", ""), request.POST.get("content", ""))
    except impact.ActionRefused as refusal:
        messages.error(request, str(refusal))
    else:
        if item.issues:
            messages.warning(request, f"{item.label} : {len(item.issues)} erreur(s) de fait à corriger.")
        else:
            messages.success(request, f"{item.label} : texte conforme à la fiche.")
    return _back_to_item(item)


# --- Résultats ----------------------------------------------------------------------------


def results(request):
    posts = pulse.measured_posts()
    platforms, moments = pulse.analyse(posts)
    return render(
        request,
        "communication_media/results.html",
        {
            "module": MODULE,
            "page_title": "Pouls des publications",
            "tables": [
                {"title": "Quelle plateforme ?", "rows": platforms, "best": pulse.recommendation(platforms)},
                {"title": "Quel moment ?", "rows": moments, "best": pulse.recommendation(moments)},
            ],
            "posts": pulse.with_registrations(posts[:15]),
            "n_posts": len(posts),
            "n_clicks": sum(post.n_clicks for post in posts),
            "min_posts": pulse.MIN_POSTS,
            "min_clicks": pulse.MIN_CLICKS,
            "simulated": pulse.has_simulated_data(),
        },
    )
