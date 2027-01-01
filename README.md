# FannFlow

Socle Django commun de la plateforme de gestion des événements culturels.

## Installation

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python manage.py migrate
python manage.py runserver
```

## Structure

- `fannflow/` : configuration globale du projet.
- `core/` : gabarit, charte graphique, navigation, composants réutilisables et routes CRUD génériques.
- `users_teams/` : Module 1 — utilisateurs et équipes.
- `events_program/` : Module 2 — événements, activités et intervenants.
- `registration_access/` : Module 3 — inscriptions, billets, présences et points d’accès.
- `resources_operations/` : Module 4 — lieux, ressources et allocations.
- `sponsors_finance/` : Module 5 — sponsors, financements et budgets.
- `communication_media/` : Module 6 — communication, médias, dossiers de presse et publications.

## Inscriptions, billets et QR

- La création d’une inscription émet automatiquement un billet associé. Les catégories sont Standard et VIP, et chacune utilise le tarif configuré sur l’événement ; pour un ancien identifiant sans événement associé, le tarif provisoire est de `10,00`.
- Le billet reste « En attente » tant que l’inscription n’est pas confirmée. Un billet payant reste aussi en attente jusqu’au paiement.
- Le type de billet de l’inscription propose uniquement Standard et VIP. Le code lisible du billet (`FF-000001`) est généré à partir de son identifiant auto-incrémenté ; le QR SVG s’affiche lorsque le billet est valide et qu’aucune visite n’est actuellement ouverte.
- Les inscriptions payantes utilisent Stripe Checkout en mode test. Le webhook Stripe signé est le mécanisme principal ; au retour de Checkout, FannFlow vérifie aussi la session directement auprès de l’API Stripe avant de confirmer le paiement. Une simple redirection du navigateur ne suffit jamais. Aucun remboursement bancaire n’est intégré.
- Un point d’accès représente une porte ou un poste de scan réel, avec un événement, un emplacement et un sens autorisé : entrée, sortie ou les deux. Il n’a pas de capacité d’accueil ; celle-ci relève de l’événement ou, si nécessaire, d’une zone distincte.
- Chaque présence représente une visite et conserve son point et son heure d’entrée ainsi que son point et son heure de sortie. Un billet ne peut avoir qu’une visite active à la fois ; après une sortie, une nouvelle entrée est permise et crée une nouvelle visite.
- La migration conserve les points d’entrée et les visites historiques. Les anciens points sont convertis en points « Entrée et sortie » ; comme l’ancien modèle ne mémorisait pas la porte de sortie, les sorties antérieures gardent ce champ vide.
- Une visite enregistrée ne peut pas être supprimée ou déplacée au moyen du CRUD. Les points d’accès utilisés par des visites liées ne peuvent pas être supprimés.
- Le module Événements fournit les événements, leurs activités et intervenants. Le responsable est un compte actif de directeur, organisateur ou administrateur du module `users_teams`. Les inscriptions et points d’accès historiques conservent leur identifiant numérique `event_id` pour compatibilité ; les nouveaux événements réutilisent leur clé primaire comme identifiant d’événement.
- La fiche publique d’un événement publié permet de demander une inscription. Les prix Standard et VIP sont exprimés en dinars tunisiens (DT) ; le billet reprend le prix correspondant configuré sur l’événement. Les anciens identifiants sans événement correspondant conservent le tarif provisoire de 10,00 DT.
- L’écran de contrôle permet de saisir le code billet lu par un scanner externe ; l’accès caméra et la lecture automatique ne sont pas inclus.
- Les tentatives de scan sont journalisées sans conserver le code QR en clair. Des règles explicables signalent les réutilisations et répétitions inhabituelles ; l’équipe décide de la suite dans « Alertes IA », sans blocage automatique.
- Le tableau Alertes IA rassemble également les paiements échoués/expirés à répétition et les incohérences signalées par Stripe. Les alertes restent soumises à une vérification humaine.
- L’assistant d’inscription utilise uniquement l’IA hébergée par OpenRouter. Il n’y a pas de réponses locales de secours ; si OpenRouter est indisponible ou mal configuré, la demande affiche une erreur. Seuls des sujets prédéfinis sont transmis et aucune donnée personnelle du participant n’est consultée.
- La prévision des arrivées n’est pas encore affichée : il faut d’abord collecter suffisamment de scans horodatés pour éviter des estimations trompeuses.
- Quand un événement est complet, un participant peut rejoindre la file d’attente. Une annulation propose la place au premier inscrit pendant 24 heures ; après expiration, la proposition passe automatiquement à la personne suivante.
- Le participant reçoit le billet PDF avec son QR code après confirmation. En mode `DEBUG`, les e-mails sont affichés dans la console ; pour l’envoi SMTP, configurez `EMAIL_BACKEND`, `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL` et `SITE_URL` dans l’environnement, sans enregistrer de secrets dans le dépôt.
- Le traitement des offres expirées s’exécute lors de l’accès aux pages d’inscription/billets et via `python manage.py process_waitlist_offers`. Pour respecter les délais même sans visites, planifiez cette commande périodiquement avec le Planificateur de tâches Windows.

### Configuration locale Stripe et OpenRouter

Ajoutez ces variables au fichier `.env` local (ne commitez et ne partagez jamais les clés) :

```env
STRIPE_SECRET_KEY=sk_test_...
STRIPE_WEBHOOK_SECRET=whsec_...
STRIPE_CURRENCY=usd
TND_TO_USD_RATE=0.32
OPENROUTER_API_KEY=sk-or-v1-...
OPENROUTER_MODEL=nvidia/nemotron-3.5-lightning:free
SCAN_FINGERPRINT_KEY=...
```

L’assistant utilise uniquement l’API compatible OpenAI d’OpenRouter. Pour ne pas être facturé, le code refuse tout modèle ne se terminant pas par `:free` et n’ajoute aucun modèle de secours payant. La limite gratuite dépend des règles actuelles d’OpenRouter. Ne transmettez jamais de clé API au dépôt. L’assistant n’envoie que des questions prédéfinies et ne consulte pas de données personnelles du participant.

Les tarifs restent enregistrés et affichés en DT dans FannFlow. Stripe Checkout facture en USD avec le taux fixe `TND_TO_USD_RATE` (1 DT = 0,32 USD dans cet exemple), arrondi au centime; la page Stripe affiche le montant USD réellement facturé. Le taux de conversion est conservé sur chaque tentative de paiement. Générez `SCAN_FINGERPRINT_KEY` avec `python -c "import secrets; print(secrets.token_urlsafe(32))"` et conservez cette clé stable : elle protège les empreintes pseudonymisées des scans. Le paiement refuse les clés Stripe qui ne commencent pas par `sk_test_`. En développement local, utilisez Stripe CLI pour transmettre les webhooks (notamment les paiements asynchrones et échecs) : `stripe listen --events checkout.session.completed,checkout.session.async_payment_succeeded,checkout.session.async_payment_failed,checkout.session.expired,payment_intent.payment_failed --forward-to localhost:8000/registration/paiement/stripe/webhook/`, puis placez la clé `whsec_...` affichée par la CLI dans `.env`. Après le retour de Checkout, FannFlow vérifie le statut de la session auprès de Stripe avec la clé secrète côté serveur; la redirection seule ne confirme jamais le paiement. Exécutez ensuite `python manage.py migrate`.

## Événements et programme

- Le tableau de bord Événements est filtrable par catégorie, statut, ville/lieu et dates. Il présente des graphiques calculés à partir des événements et inscriptions confirmées, les entrées réellement enregistrées, le taux de remplissage, une carte des événements publiés à venir et un calendrier interactif par jour, semaine ou mois avec horaires et lieux. Les organisateurs/directeurs voient leurs événements affectés ; les administrateurs voient l’ensemble.
- Les événements ont un statut de publication (brouillon, publié ou annulé) et un état de cycle de vie calculé à partir de leurs dates. Seuls les événements publiés sont visibles dans le catalogue public.
- Les événements ne peuvent pas être supprimés tant que des inscriptions ou points d’accès les référencent ; ils peuvent être annulés ou dépubliés à la place.
- Les activités sont datées à l’intérieur de leur événement et peuvent être liées à plusieurs intervenants.
- Les événements utilisent des illustrations SVG locales par catégorie et peuvent recevoir une image JPG, PNG ou WEBP (5 Mo maximum). Les images importées sont stockées sous `MEDIA_ROOT/events/<categorie>/` et supprimées avec l’événement ou après leur remplacement.
- Toutes les listes du module Événements sont recherchables, triables et paginées ; les exports CSV et PDF reprennent les filtres actifs.
- Le formulaire d’événement permet de choisir un lieu enregistré ou de rechercher/sélectionner un emplacement tunisien sur une carte OpenStreetMap. Les coordonnées vérifiées créent un lieu associé à l’événement ; si Leaflet ou le géocodage est indisponible, la saisie textuelle reste possible. L’attribution OpenStreetMap reste visible.
- La recherche de lieux passe par le proxy Django, sans autocomplétion, avec cache et limitation des requêtes. En production, configurez `FANNFLOW_NOMINATIM_USER_AGENT` avec un identifiant et un contact de l’application, ainsi qu’un cache partagé pour appliquer la limite de requêtes entre plusieurs workers. Les URL peuvent être configurées avec `FANNFLOW_NOMINATIM_API_URL` et `FANNFLOW_OSM_TILE_URL`.
- Le catalogue public utilise une pagination Django de neuf événements par page. Recherche, catégorie, lieu, période, état et tri sont appliqués en base et conservés lors de la navigation.
- L’organisateur peut définir l’âge minimum et/ou maximum accepté. La condition est affichée sur la fiche publique et contrôlée à l’inscription d’après la date de naissance du profil ; pour vérifier une restriction d’âge, la date de naissance est obligatoire. Le billet VIP a son propre prix.

## Ajouter un CRUD dans une branche

1. Depuis `main`, exécutez `git pull origin main`, puis créez `git checkout -b module-NOM-MODULE`.
2. Ajoutez les modèles Django dans `<application>/models.py` et créez les migrations.
3. Ajoutez les formulaires du module en héritant de `core.forms.FannFlowModelForm`.
4. Remplacez les fonctions placeholder de `<application>/views.py` par les vues réelles.
5. Déclarez les nouvelles routes avant `crud_patterns` dans `<application>/urls.py`.
6. Étendez les gabarits `core/layouts/list.html`, `form.html`, `detail.html` et `confirm_delete.html`.
7. Testez avec `python manage.py makemigrations`, `python manage.py migrate` et `python manage.py test`.
8. Ouvrez une Pull Request vers `main` sans modifier les fichiers du socle sans accord de l’équipe.

## Choix simples d’ambiguïté

- Le cahier indique « 24 tables » puis une répartition de 26 tables : les 26 entités nominatives détaillées sont retenues.
- Les modules sont implémentés progressivement dans leurs branches ; le CRUD Inscriptions et Accès comprend les inscriptions, billets, présences et points d’accès.
- Les polices Roboto, Inter et JetBrains Mono sont chargées depuis Google Fonts avec un repli sans-serif du navigateur.
- L’écran de connexion présente les options prévues, mais aucune authentification réelle n’est activée dans le socle.
