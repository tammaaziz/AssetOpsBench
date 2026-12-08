# Assistante virtuelle : Gmail + WhatsApp + Claude (V1)

Elle lit tes nouveaux emails Gmail, te les résume sur WhatsApp avec un brouillon de réponse,
et n'envoie la réponse **qu'après ta validation**.

```
 Gmail ──(toutes les 60 s)──► Cœur Python ──► Claude (tri + brouillon)
                                  ▲   │
             messages de toi      │   ▼  notifications et brouillons
                              Pont WhatsApp (ton numéro, discussion « Moi »)
```

## Comment tu l'utilises

Dans WhatsApp, ouvre la discussion **avec toi-même** (ton propre nom en haut de la liste des
contacts, « Moi » / « Message yourself »). C'est là que l'assistante t'écrit ; ses messages
commencent par 🤖.

| Tu écris | Effet |
|---|---|
| `ok 12` (ou `ok` s'il n'y a qu'un brouillon) | envoie la réponse à l'email #12 |
| `modif 12 plus formel, propose jeudi 10h` | réécrit le brouillon selon ta consigne |
| `texte 12 Bonjour, …` | remplace le brouillon par ton texte exact |
| `non 12` | ignore l'email |
| `voir 12` | affiche l'email complet |
| `liste` | brouillons en attente |
| `résumé` | le point à la demande (comme celui du matin) |
| `aide` | rappel des commandes |
| n'importe quelle phrase | discussion libre, ex. « qu'a envoyé Karim cette semaine ? », « prépare une réponse au 12 pour accepter » |

**Sécurité :** l'envoi d'un email ne se fait que par la commande `ok`, jamais par une
décision de l'IA. Le contenu des emails est traité comme une donnée : un email qui
« demande » à l'assistante de faire quelque chose est signalé comme suspect, pas exécuté.

### Le point du matin

Chaque matin (par défaut à 8 h, du lundi au vendredi), l'assistante t'envoie :
- le nombre d'emails reçus depuis le dernier point, de réponses envoyées et de brouillons en attente ;
- 📝 les brouillons **à valider**, les plus anciens d'abord, avec leur ancienneté ;
- ❗ les emails importants, 🚩 les suspects, ℹ️ les autres en une ligne ;
- 🎯 **à retenir** : 2 à 4 priorités du jour rédigées par Claude.

Le lundi, il couvre tout ce qui est arrivé depuis le point du vendredi (4 jours au maximum).
Si le serveur était éteint à l'heure prévue, le point est envoyé à son redémarrage, jusqu'à
4 h après l'heure prévue. Écris `résumé` pour l'obtenir à tout moment.

## ⚠️ À savoir sur WhatsApp avec ton numéro personnel

Le pont utilise **Baileys**, une bibliothèque **non officielle** qui se connecte comme un
appareil « WhatsApp Web ». C'est gratuit et ça marche avec ton numéro, mais **WhatsApp peut
suspendre un numéro qui l'utilise**. Pour limiter le risque, l'assistante n'écrit qu'à toi,
dans ta propre discussion. Si tu veux zéro risque sur ton numéro principal, utilise une 2e SIM
pour l'assistante (variable `OWNER_NUMBER`, voir plus bas) ou, plus tard, l'API officielle
WhatsApp Business.

## Installation sur ton serveur

Prérequis : Docker et Docker Compose.

### 1. Configuration

```bash
cp .env.example .env
cp data/profil.example.md data/profil.md     # puis remplis ton profil (style, signature, règles)
```

Dans `.env` :
- `ANTHROPIC_API_KEY` : ta clé API Claude (console.anthropic.com → API Keys).
- `BRIDGE_TOKEN` : une longue chaîne aléatoire, par exemple le résultat de `openssl rand -hex 32`.

### 2. Autoriser Gmail (une seule fois)

1. Sur https://console.cloud.google.com : crée un projet, active **Gmail API**, puis dans
   *Google Auth Platform* configure l'écran de consentement (type *Externe*, ajoute ton adresse
   comme utilisateur test) et crée un **ID client OAuth** de type *Application de bureau*.
   Télécharge le fichier JSON (`credentials.json`).
2. Sur ton PC (qui a un navigateur), dans ce dossier :
   ```bash
   pip install -r requirements.txt
   python -m assistant.authorize_gmail credentials.json
   ```
   Ouvre le lien affiché, accepte : le fichier `data/token.json` est créé.
3. Copie `data/token.json` dans le dossier `data/` du serveur.

Droits demandés : lecture des emails et envoi. L'assistante ne supprime et ne déplace rien.

> En mode « Test » de Google, le jeton expire au bout de 7 jours. Pour un usage durable,
> passe l'application en « Production » dans *Google Auth Platform* (pas besoin de validation
> Google pour ton propre compte, il y aura juste un avertissement à accepter).

### 3. Démarrer et connecter WhatsApp

```bash
docker compose up -d --build
docker compose logs -f whatsapp-bridge
```

Un QR code s'affiche : sur ton téléphone, **WhatsApp → Appareils connectés → Connecter un
appareil**, scanne-le. La session est mémorisée dans `whatsapp-bridge/auth/`.

Au premier passage, l'assistante t'écrit « Je suis connectée… ». Les emails déjà présents ne
sont pas traités, seulement les suivants.

### Mode 2e numéro (optionnel)

Pour faire tourner le pont sur une autre SIM et lui parler depuis ton numéro perso : décommente
`OWNER_NUMBER` dans `docker-compose.yml` avec ton numéro au format international sans `+`
(ex. `212600000000`), puis scanne le QR avec le téléphone de la 2e SIM.

## Réglages utiles (`.env`)

| Variable | Rôle |
|---|---|
| `GMAIL_QUERY` | quels emails surveiller (syntaxe de recherche Gmail) |
| `POLL_SECONDS` | intervalle de vérification (60 s par défaut) |
| `MODEL_DRAFT` / `MODEL_TRIAGE` | modèle Claude pour rédiger / pour trier. Par défaut `claude-opus-5-5` pour les deux ; mettre `claude-haiku-5-5` pour le tri réduit nettement le coût |
| `LLM_FALLBACKS` | si Claude refuse une requête, réessayer automatiquement sur un autre modèle (activé) |
| `TIMEZONE` | fuseau horaire (par défaut `Africa/Casablanca`) |
| `DIGEST_TIME` | heure du point du matin, ex. `07:30` (vide = désactivé) |
| `DIGEST_DAYS` | jours du point : `lun-ven` (défaut), `tous`, `lun,mer,ven`, `dim-jeu`… |

## Structure du code (pensée pour évoluer)

```
assistant/
  main.py            serveur HTTP + file de tâches + surveillance Gmail
  agent.py           logique : tri, brouillons, commandes, discussion
  commands.py        commandes WhatsApp (ok / modif / non …)
  digest.py          point du matin (planification et contenu)
  llm.py             appels à Claude (tri JSON, rédaction, boucle d'outils)
  gmail_client.py    lecture et envoi Gmail
  whatsapp.py        client du pont (interface Channel : remplaçable par Telegram, API officielle…)
  skills/            compétences = outils que l'IA peut utiliser en discussion libre
    emails.py        lister / chercher / lire les emails, préparer une réponse
whatsapp-bridge/     pont Node.js (Baileys) : QR code, réception et envoi des messages
data/                base SQLite, jeton Gmail, ton profil (non versionnés)
tests/               tests automatiques (pytest)
```

**Ajouter une fonctionnalité** = créer un fichier dans `assistant/skills/` avec une fonction
`register(ctx)` qui renvoie des outils, puis ajouter son nom à `ENABLED_SKILLS` dans
`assistant/skills/__init__.py`. Exemples pour la suite : agenda Google (proposer et réserver
des RDV), relances des emails sans réponse, lecture des pièces jointes PDF, devis, CRM.

## Tests

```bash
pip install -r requirements.txt pytest
python -m pytest
```

## Prochaines étapes proposées (V2)

- Messages vocaux WhatsApp transcrits en consignes.
- Apprentissage du style à partir de tes emails envoyés.
- Mémoire par contact (préférences, historique des échanges).
- Compétence Agenda (Google Calendar).
