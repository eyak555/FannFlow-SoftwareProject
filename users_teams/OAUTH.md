# Connexion Google / GitHub (OAuth) — Module 1

Bibliothèque : [django-allauth](https://docs.allauth.org/) 65.13.1, utilisée **uniquement** pour la
connexion Google / GitHub. La connexion par email, l'inscription et les rôles restent ceux de `users_teams`.

## Installation

```powershell
venv\Scripts\python.exe -m pip install -r requirements.txt
venv\Scripts\python.exe manage.py migrate
copy .env.example .env
```

Puis renseigner `.env` (ignoré par Git, jamais commité) :

| Fournisseur | Où créer l'application | Adresse de retour (callback) à déclarer |
|---|---|---|
| Google | console.cloud.google.com → API et services → Identifiants → « ID client OAuth » (Application Web) | `http://localhost:8000/comptes/google/login/callback/` |
| GitHub | github.com → Settings → Developer settings → OAuth Apps → « New OAuth App » | `http://localhost:8000/comptes/github/login/callback/` |

Variables : `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`.
Redémarrer `runserver` après modification. Sans identifiants, le bouton du fournisseur reste affiché mais désactivé.
L'adresse doit être exactement `localhost:8000` (pas `127.0.0.1`), sinon le fournisseur refuse le retour.

## Règles métier

| Situation | Résultat |
|---|---|
| Nouvel email | Compte **Participant** actif créé (nom/prénom du fournisseur), sans mot de passe local |
| Email déjà connu et **vérifié** par Google/GitHub | Connexion au compte FannFlow existant, rôle inchangé, compte externe lié |
| Email non vérifié par le fournisseur | Jamais de connexion à un compte existant |
| Compte FannFlow inactif | Connexion refusée (« Compte inactif ») |
| Données du fournisseur | Ne donnent jamais de rôle Administrateur / Directeur / Organisateur |
| Redirection | Comme la connexion par email : espace de gestion ou accueil selon le rôle, ou `next` |

**Mot de passe après liaison** : FannFlow ne vérifie pas encore les emails. Au premier passage par
Google/GitHub sur un compte existant, allauth désactive l'ancien mot de passe : quelqu'un a pu créer ce
compte avec l'email d'une autre personne (protection anti-détournement). L'utilisateur est prévenu et
définit un nouveau mot de passe dans « Mon profil » ; le formulaire ne demande alors pas l'ancien.

## Sécurité

- Le bouton envoie un **POST** avec jeton CSRF ; un simple lien (GET) affiche une page de confirmation.
- `state` vérifié au retour, **PKCE** activé pour Google, jetons d'accès non stockés.
- Secrets lus depuis l'environnement / `.env`, jamais dans le code.

## Fichiers

- `users_teams/oauth.py` : adaptateurs allauth (rôle, redirection, avertissement mot de passe) et liste des boutons.
- `users_teams/oauth_urls.py` : routes `/comptes/…` ; les pages d'allauth en double redirigent vers celles de FannFlow.
- `users_teams/templates/socialaccount/`, `account/account_inactive.html` : écrans allauth au style du template.
- `users_teams/templates/users_teams/components/oauth_buttons.html` : boutons (connexion et inscription).
- `fannflow/settings.py` : section « django-allauth », chargement de `.env`.
- `users_teams/test_oauth.py` : 17 tests (fournisseurs simulés, aucun appel réseau).

## Limites

- Pas d'écran pour délier un compte Google/GitHub (à faire si besoin, depuis « Mon profil »).
- En production : déclarer les adresses de retour du vrai domaine en HTTPS chez chaque fournisseur.
