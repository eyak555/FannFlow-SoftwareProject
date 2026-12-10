from django.contrib import messages
from django.db.models import Case, Count, F, IntegerField, Value, When
from django.db.models.functions import Lower
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils import timezone
from django.views.decorators.http import require_POST
from django.views.generic import CreateView, DeleteView, DetailView, ListView, UpdateView

from core.placeholders import render_crud_placeholder
from events_program.models import Event

from .entities import MODULE
from .forms import CommunicationForm, MediaContactForm, MediaForm, PressKitForm, PublicationForm
from .models import Communication, Media, MediaContact, PressKit, Publication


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

    def get_template_names(self):
        return [f"communication_media/{self.crud.template_dir}/detail.html"]

    def get_context_data(self, **kwargs):
        return super().get_context_data(
            page_title=label_of(self.object),
            update_url=reverse(self.crud.url_name("update"), args=[self.object.pk]),
            delete_url=reverse(self.crud.url_name("delete"), args=[self.object.pk]),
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
    )
    messages.success(
        request,
        "Copie créée en brouillon : changez la plateforme ou la date, puis enregistrez.",
    )
    return redirect("communication_media:publication_update", pk=copy.pk)
