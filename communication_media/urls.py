from django.urls import include, path
from core.routing import crud_patterns
from . import views

app_name = "communication_media"


def entity_patterns(crud, list_view=None, detail_view=None):
    """Cinq routes CRUD d'une entité, sur les mêmes chemins que le socle.

    Les chemins reprennent le slug de ``entities.py`` : les noms génériques
    (``entity_list``, ``entity_create``…) utilisés par la navigation du socle
    mènent donc aussi à ces vues réelles.
    """
    slug, prefix = crud.slug, crud.url_prefix
    list_view = list_view or views.EntityListView.as_view(crud=crud)
    detail_view = detail_view or views.EntityDetailView.as_view(crud=crud)
    return [
        path(f"{slug}/", list_view, name=f"{prefix}_list"),
        path(f"{slug}/nouveau/", views.EntityCreateView.as_view(crud=crud), name=f"{prefix}_create"),
        path(f"{slug}/<int:pk>/", detail_view, name=f"{prefix}_detail"),
        path(f"{slug}/<int:pk>/modifier/", views.EntityUpdateView.as_view(crud=crud), name=f"{prefix}_update"),
        path(f"{slug}/<int:pk>/supprimer/", views.EntityDeleteView.as_view(crud=crud), name=f"{prefix}_delete"),
    ]


# Les routes réelles passent avant les routes génériques du socle
# (``crud_patterns``), qui ne servent plus que la page d'accueil du module.
urlpatterns = [
    path("media-contacts/", views.MediaContactListView.as_view(), name="media_contact_list"),
    path("media-contacts/nouveau/", views.MediaContactCreateView.as_view(), name="media_contact_create"),
    path("media-contacts/<int:pk>/", views.MediaContactDetailView.as_view(), name="media_contact_detail"),
    path("media-contacts/<int:pk>/modifier/", views.MediaContactUpdateView.as_view(), name="media_contact_update"),
    path("media-contacts/<int:pk>/supprimer/", views.MediaContactDeleteView.as_view(), name="media_contact_delete"),
    *entity_patterns(views.COMMUNICATION_CRUD),
    *entity_patterns(
        views.MEDIA_CRUD,
        list_view=views.MediaListView.as_view(),
        detail_view=views.MediaDetailView.as_view(),
    ),
    path("media/<int:pk>/fichier/", views.media_file, name="media_file"),
    *entity_patterns(views.PRESS_KIT_CRUD),
    *entity_patterns(views.PUBLICATION_CRUD),
    path("publications/<int:pk>/annuler/", views.publication_cancel, name="publication_cancel"),
    path("publications/<int:pk>/dupliquer/", views.publication_duplicate, name="publication_duplicate"),
    path("communications/<int:pk>/archiver/", views.communication_archive, name="communication_archive"),
    # Seule partie publique : la redirection des liens suivis (voir links.py).
    path("l/", include("communication_media.links")),
    path("campagnes/", views.campaign_list, name="campaign_list"),
    path("campagnes/creer/", views.campaign_create, name="campaign_create"),
    path("campagnes/<int:pk>/", views.campaign_detail, name="campaign_detail"),
    path("campagnes/<int:pk>/etape/", views.campaign_step, name="campaign_step"),
    path("campagnes/textes/<int:pk>/approuver/", views.campaign_item_approve, name="campaign_item_approve"),
    path("campagnes/textes/<int:pk>/ecarter/", views.campaign_item_reject, name="campaign_item_reject"),
    path("campagnes/textes/<int:pk>/modifier/", views.campaign_item_edit, name="campaign_item_edit"),
    path("publications/<int:pk>/envoyer/", views.publication_send, name="publication_send"),
    path("publications/<int:pk>/confirmer/", views.publication_settle, name="publication_settle"),
    path("publications/<int:pk>/qr/", views.publication_qr, name="publication_qr"),
    path("resultats/", views.results, name="results"),
    path("suivi/", views.follow_up, name="follow_up"),
    path("suivi/<int:pk>/", views.event_follow_up, name="event_follow_up"),
    path("suivi/<int:pk>/analyser/", views.event_analyse, name="event_analyse"),
    path("suivi/<int:pk>/pause/", views.event_pause, name="event_pause"),
    path("suivi/<int:pk>/reprendre/", views.event_resume, name="event_resume"),
    path("alertes/<int:pk>/corriger/", views.alert_apply, name="alert_apply"),
    path("alertes/<int:pk>/confirmer/", views.alert_confirm, name="alert_confirm"),
    path("alertes/<int:pk>/rectifier/", views.alert_rectify, name="alert_rectify"),
    path("communications/<int:pk>/conference/", views.conference, name="conference"),
    path("communications/<int:pk>/conference/lancer/", views.conference_hold, name="conference_hold"),
    path("questions/<int:pk>/repondre/", views.question_answer, name="question_answer"),
    *crud_patterns(views),
]
