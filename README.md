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

## Feuille de route IA

L’intégration IA du module Événements & Programme suit cet ordre de développement :

1. **AI Event Architect** — génération intelligente de propositions d’événements à partir des données Event et Activity.
2. **AI Attendance Predictor** — préparation du jeu de données, entraînement des modèles et comparaison des performances.
3. **AI Event Vision** — analyse Computer Vision des images et vidéos, avec une gestion dédiée des ressources et du stockage.

### Configuration d’AI Event Architect

AI Event Architect utilise un fournisseur compatible avec l’API de chat OpenAI. Configurez les variables d’environnement suivantes :

```powershell
$env:FANNFLOW_AI_EVENT_ARCHITECT_API_URL="https://example.test/v1/chat/completions"
$env:FANNFLOW_AI_EVENT_ARCHITECT_API_KEY="clé-fournisseur"
$env:FANNFLOW_AI_EVENT_ARCHITECT_MODEL="modele-configure"
$env:FANNFLOW_AI_EVENT_ARCHITECT_TIMEOUT="30"
python manage.py runserver
```

La clé n’est jamais enregistrée dans la base ni affichée dans l’interface. Sans configuration, l’interface explique clairement que le fournisseur IA est indisponible.

Après génération, **Compléter et créer l’événement** ouvre le formulaire Événement prérempli. Renseignez les dates obligatoires puis cliquez sur **Créer l’événement** : il sera enregistré comme un événement normal et visible dans la liste. Si aucune image n’est téléversée, une image est choisie au hasard dans le dossier de sa catégorie et copiée dans `media/events/<categorie>/`. Si ce dossier de thème est vide, l’illustration SVG actuelle de la catégorie reste utilisée.

Déposez vos propres fichiers JPG, JPEG, PNG ou WEBP (5 Mo maximum) dans ces dossiers déjà créés :

- `events_program/static/events_program/images/themes/hackathon/`
- `events_program/static/events_program/images/themes/music_festival/`
- `events_program/static/events_program/images/themes/film_festival/`
- `events_program/static/events_program/images/themes/conference/`
- `events_program/static/events_program/images/themes/cultural/`
- `events_program/static/events_program/images/themes/workshop/`
- `events_program/static/events_program/images/themes/other/`

Les images déjà présentes directement dans `events_program/static/events_program/images/` sont aussi reconnues par leur nom (`hackathon.jpg`, `festival de musique.jpg`, `festival de cinema.jpg`, `conferance.jpg`, `event culturel.jpg`, `atelier.jpg`, `autre.jpg`). Pour ajouter plusieurs images à une catégorie, placez-les plutôt dans le sous-dossier correspondant. Par exemple, une proposition d’atelier de fabrication de tapis traditionnels est classée `workshop`. Les images doivent être libres d’utilisation ou appartenir à votre organisation. Pour transférer l’application en production, incluez les images dans les fichiers statiques déployés.

### AI Attendance Predictor

Installez les dépendances, appliquez les migrations, puis importez un export agrégé :

```powershell
pip install -r requirements.txt
python manage.py migrate
python manage.py import_meetup_stats "C:\chemin\vers\events.csv"
python manage.py train_attendance_predictor
```

Le fichier importé doit contenir les colonnes d’événement, date, format distant, présences, RSVP et liste d’attente. La commande accepte aussi le décalage de colonnes produit par l’exporteur Meetup fourni. Elle importe uniquement les statistiques agrégées, jamais les CSV de participants. L’archive fournie contient le code du collecteur mais pas d’export `events.csv` ; elle ne fournit donc pas de données d’entraînement à importer directement. N’exécutez pas le collecteur pour cette intégration : il exige un cookie Meetup et exporte aussi des données personnelles. Le fichier issu d’un autre groupe Meetup peut présenter un biais de domaine et n’est pas nécessairement représentatif des événements culturels tunisiens.

L’entraînement est une commande distincte des requêtes web. Elle compare un modèle Random Forest à une référence basée sur le taux moyen de présence par validation chronologique et enregistre le modèle localement dans `var/ai_models/`. Après tout nouvel import, relancez l’entraînement. Les événements FannFlow terminés ne sont utilisés que si les inscriptions confirmées et des entrées effectivement scannées sont disponibles. Une prédiction n’est présentée qu’avec au moins dix événements d’entraînement exploitables.

Pour tester le parcours sans historique réel, utilisez `python manage.py train_attendance_predictor --synthetic-demo`. La page indiquera explicitement qu’il s’agit d’un modèle de démonstration synthétique ; ses scores ne sont pas des performances réelles. Le projet ne relie pas encore les présences aux activités : une prédiction d’affluence par activité nécessitera une collecte de données dédiée.

## Assistant vocal des visiteurs

Un assistant flottant est disponible sur les pages publiques. Il répond en français, en anglais ou en derja tunisienne à des demandes de recherche par période, catégorie ou lieu, en s’appuyant uniquement sur les événements publiés. Il présente les premiers résultats et un lien vers le catalogue avec les mêmes filtres. Cette première version utilise des règles locales sur les questions ; elle ne nécessite pas de clé API ni de fournisseur d’IA payant et ne répond pas à des questions générales hors du catalogue.

La dictée et la lecture vocale utilisent les fonctions du navigateur. L’accès au microphone demande l’autorisation de la personne et n’est activé qu’après son clic. La prise en charge de la dictée dépend du navigateur ; `ar-TN` et les voix en derja ne sont pas disponibles partout. Le champ texte reste utilisable si la dictée ou la voix arabe n’est pas prise en charge. Selon le navigateur, la reconnaissance vocale peut nécessiter son propre service en ligne.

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
