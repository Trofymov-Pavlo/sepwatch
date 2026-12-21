# SepWatch

[![CI](https://github.com/Trofymov-Pavlo/sepwatch/actions/workflows/ci.yml/badge.svg)](https://github.com/Trofymov-Pavlo/sepwatch/actions/workflows/ci.yml)

*[English version](README.en.md)*

**SepWatch anticipe les pertes de séparation entre avions au-dessus de la Suisse.** Il suit les pistes ADS-B, prédit leur trajectoire sur dix minutes et signale les paires qui risquent de passer à moins de 5 milles nautiques horizontalement et de 1 000 pieds verticalement.

Sur quatre heures de trafic synthétique de test, LightGBM ramène l’erreur horizontale moyenne à deux minutes de **911 à 623 m**. Avec un seuil de probabilité de 0,5, les fausses alertes passent de **67,2 à 20 par heure** à rappel égal. Le préavis médian diminue de 110 secondes.

> Démonstrateur expérimental sur trafic synthétique. Aucun usage opérationnel.

## Essayer SepWatch

```bash
git clone https://github.com/Trofymov-Pavlo/sepwatch.git
cd sepwatch
```

**Sans installation**, ouvre [docs/demo.html](docs/demo.html) dans un navigateur après le clonage. Clique sur **Lecture** pour suivre en 19 secondes un croisement précalculé par LightGBM. Les trois boutons permettent de revoir la détection, le passage en alerte courte et la distance minimale. Le fichier fonctionne hors ligne.

**Pour le radar complet**, lance `docker compose up --build` puis ouvre [localhost:8080](http://localhost:8080). Les modèles et deux heures de trafic synthétique sont inclus. Aucun compte OpenSky n’est nécessaire. Le fond de carte utilise Internet.

1. Clique sur une alerte pour centrer la carte sur le rapprochement prévu.
2. Sélectionne un avion et compare la prévision LightGBM à celle à vitesse constante.
3. Mets le rejeu en pause et déplace le curseur pour examiner une autre rencontre.

Arrêt depuis la racine du dépôt avec `docker compose down`. [Développement local](#développement-local) · [Évaluation](docs/EVALUATION.md) · [Architecture](docs/ARCHITECTURE.md)

![Démo SepWatch : une alerte apparaît, passe en STCA, puis comparaison LightGBM / vitesse constante](docs/demo.gif)

*Rejeu de trafic synthétique. Au même instant, 5 alertes avec LightGBM et P(conflit) ≥ 0,5, contre 9 avec l'extrapolation linéaire. Les chiffres sur l'ensemble des journées de test sont ci-dessous.*

## Résultats

Sur des journées de test jamais vues à l'entraînement (trafic synthétique, voir les limites plus bas) :

| Prédicteur | Rappel | Fausses alertes / h | Erreur moy. à 2 min | Erreur moy. à 2 min en manœuvre |
|---|---|---|---|---|
| Vitesse constante (CV) | 100 % | 67 | 911 m | 1360 m |
| Virage constant (CTRV) | 100 % | 78 | 1192 m | 2405 m |
| **LightGBM (résidus)** | **100 %** | **51 (−24 %)** | **623 m (−32 %)** | **403 m (−70 %)** |
| **LightGBM + P(conflit) ≥ 0,5** | **100 %** | **20 (−70 %)** | idem | idem |

Avec la probabilité de conflit, l'alerte arrive un peu plus tard : 6 min 20 s avant la perte de séparation (médiane), contre 8 min 10 s avec CV. Le seuil règle ce compromis entre fausses alertes et préavis.

Détails, erreurs à chaque horizon et limites : [docs/EVALUATION.md](docs/EVALUATION.md) ([English](docs/EVALUATION.en.md)).

### Quand la vitesse constante échoue-t-elle ?

À deux minutes, l’erreur horizontale moyenne atteint **2 032 m en montée** contre **770 m en croisière**. Ces deux cas extrêmes montrent comment un virage ou une mise en palier éloigne l’avion de la position prévue.

![Trajectoires prévues et observées pendant un virage et une mise en palier](docs/cv/examples.png)

<details>
<summary>Répartition des 44 261 prédictions et erreurs par horizon</summary>

![Répartition des prédictions par phase de vol](docs/cv/phases.png)

![Erreurs horizontale et verticale par phase et par horizon](docs/cv/errors.png)

Le nombre de positions observables diminue avec l’horizon. À deux minutes, le palier bas ne représente que 79 des 39 646 observations.

</details>

[Voir les erreurs par phase de vol](docs/EVALUATION.md#où-la-vitesse-constante-échoue-t-elle) · [Reproduire les trois graphiques](backend/exploration.ipynb)

## Fonctionnement

```
OpenSky / replay ─► nettoyage ─► Kalman 3D (LV95) ─► prédiction (CV / CTRV / GBM)
                                                          │
          écran radar ◄─ WebSocket ◄─ alertes (hystérésis) ◄─ CPA exact par segments
```

- **Ingestion** : client OpenSky OAuth2 avec un budget de crédits quotidien et un polling adaptatif (plus fréquent en heures de pointe). Gestion des erreurs 429/5xx avec backoff.
- **Tracking** : filtre de Kalman 3D à vitesse constante dans le plan suisse **LV95** (EPSG:2056), avec correction de la convergence des méridiens sur les caps.
- **Prédiction** : extrapolation linéaire, virage constant, ou LightGBM. Le modèle prédit le résidu de l'extrapolation linéaire dans le repère de l'avion (le long de la route et en travers).
- **Incertitude** : des modèles quantiles (p10/p90), calibrés par une correction conforme (couverture horizontale de 79–80 % pour 80 % visés), donnent un couloir d'incertitude affiché sur l'écran.
- **Probabilité de conflit** : Monte-Carlo sur les trajectoires incertaines (200 tirages par paire, tirages communs pour un rejeu déterministe), avec alerte au-dessus d'un seuil.
- **Détection** : pré-filtre KD-tree, puis calcul **exact** de la perte de séparation entre deux échantillons (inégalité quadratique à l'horizontale, linéaire à la verticale). Aucun conflit n'est manqué entre deux pas de temps.
- **Alertes** : confirmation sur 2 cycles et résolution sur 3, pour éviter le clignotement. Passage de MTCD à STCA dans la même alerte, acquittement, et vérité terrain calculée après coup (vraie ou fausse alerte).
- **Replay** : le mode live et le mode replay passent par exactement le même pipeline. On peut faire une démo à toute heure et évaluer dans les conditions réelles.
- **Interface** : React, MapLibre et deck.gl ; leader lines, étiquettes, liens de conflit, point de CPA, liste des alertes, barre de replay, choix du prédicteur à chaud, et superposition des trajectoires prévues par deux prédicteurs pour un avion sélectionné (trait plein et pointillés, écart à 2 et 5 min). Une page de statistiques montre les avions suivis, les paires en alerte et le devenir des alertes par prédicteur.

Architecture complète : [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Backlog : [docs/BACKLOG.md](docs/BACKLOG.md).

## Développement local

Avec Python 3.12, uv et Node.js 22, ouvre deux terminaux à la racine du dépôt.

```bash
# Terminal 1
cd backend
uv run --frozen --extra ml sepwatch serve --mode replay --replay data/sample
```

```bash
# Terminal 2
cd web
npm ci
npm run dev  # http://localhost:5173
```

Pour reproduire le seuil du GIF avec Docker, lance `SEPWATCH_CONFLICT_PROBABILITY_THRESHOLD=0.5 docker compose up --build` depuis la racine. Par défaut, le détecteur utilise les trajectoires nominales.

Pour régénérer la démo hors ligne depuis la racine, lance `uv run --project backend --frozen --extra ml python scripts/export_encounter.py`.

Le GIF ci-dessus se régénère avec `uv run scripts/record_demo.py` (demande Google Chrome et `npm ci` dans `web/`).

## Données réelles (OpenSky)

1. Crée un client API dans ton compte OpenSky, puis copie `.env.example` en `backend/.env` et remplis-le.
2. Enregistre le trafic (laisse tourner plusieurs jours) :
   ```bash
   cd backend && uv run sepwatch record        # data/raw/date=.../hour=.../*.parquet
   ```
3. En direct : `uv run --extra ml sepwatch serve --mode live`.

### Enregistrement continu sur VPS

Dans `backend/.env`, renseigne les deux identifiants OpenSky et `SEPWATCH_NTFY_URL` (URL HTTPS complète du sujet ntfy auquel tu es abonné). Pour un sujet protégé, ajoute un jeton de publication dans `SEPWATCH_NTFY_TOKEN`. Depuis la racine du dépôt, lance la collecte indépendamment de la démo.

```bash
docker compose -p sepwatch-record --env-file backend/.env -f compose.record.yml up -d --build
docker compose -p sepwatch-record --env-file backend/.env -f compose.record.yml logs -f
```

Les fichiers Parquet restent dans `backend/data/raw` sur l’hôte. Surveille l’espace disque, aucune purge automatique n’est prévue. Chaque minute, le service `watchdog` vérifie la date du dernier lot contenant au moins une position valide. Après une heure sans données, y compris au premier démarrage, il envoie une alerte par interruption et réessaie en cas d’échec. Il fonctionne si l’enregistreur s’arrête, mais une panne du VPS lui-même nécessite une surveillance externe.

Le service `daily` regroupe les fichiers horaires de chaque journée UTC terminée dans `backend/data/processed/daily/date=AAAA-MM-JJ/traffic.parquet`. Au démarrage, puis toutes les heures, il rattrape les journées manquantes et remplace les exports dont une source a été modifiée. Les données brutes sont conservées.

### Archive TimescaleDB facultative

Le serveur peut archiver les observations brutes, les pistes confirmées, les alertes et leurs événements. À la racine, ajoute à `.env` deux valeurs hexadécimales distinctes pour `DB_PASSWORD` et `DB_WRITER_PASSWORD` (génère chacune avec `openssl rand -hex 24`). Conserve-les après l’initialisation du volume. La base ne publie aucun port. Le backend utilise le rôle limité `sepwatch_writer`.

```bash
make migrate
docker compose -f docker-compose.yml -f compose.db.yml up -d --build
make db-test
```

Le dernier appel utilise le projet isolé `sepwatch-db-test`. Il applique deux fois les migrations, vérifie les politiques et chronomètre la validation de 10 000 observations avec pistes et alertes. L’objectif est de 5 000 observations/s. La compression après 7 jours et la rétention de 90 jours suivent les horodatages des observations et des événements. Un replay ancien peut donc être purgé rapidement. Ces politiques ne couvrent ni les tables de synthèse ni les fichiers Parquet.

Le serveur soumet ses cycles à une file de 32 éléments. Si elle est pleine, le nouveau cycle est perdu. Une transaction en échec est abandonnée, puis le cycle suivant réessaie la connexion. Les compteurs `database` de `/api/stats` indiquent les cycles en file, écrits, échoués et rejetés. Chaque retour en arrière du replay crée un nouvel identifiant de session.

### Démo HTTPS en lecture seule

Sur un serveur avec Docker Compose, pointe le DNS vers le serveur et ouvre les ports TCP 80 et 443. Remplace le domaine d’exemple par ton domaine.

```bash
SITE_ADDRESS=demo.example.org docker compose -p sepwatch-demo -f compose.demo.yml up -d --build
```

Caddy gère le certificat et refuse les requêtes d’écriture. Le replay synthétique de deux heures tourne en boucle à vitesse ×10. Le public peut explorer les pistes et les statistiques. Aucun identifiant OpenSky n’est transmis aux conteneurs de démo.

### Essayer le modèle compact

Depuis la racine, `SEPWATCH_MODEL_DIR=/app/models/compact docker compose up --build` lance le radar avec les poids compacts. Sans Docker, depuis `backend/`, utilise `SEPWATCH_MODEL_DIR=../models/compact uv run --extra ml sepwatch serve`. Le profil par défaut conserve les poids de la démo. Le profil compact atteint 3 895 m d’erreur horizontale moyenne à cinq minutes contre 4 972 m à vitesse constante sur les deux journées synthétiques de test. [Évaluation complète](docs/compact/EVALUATION.md) · [Méthode et latence](models/compact/model_card.md).

### Préparer un échantillon de replay

Depuis `backend/`, lance `uv run sepwatch sample data/raw`. La commande choisit une fenêtre de deux heures avec un maximum de positions en vol, sans interruption supérieure à deux minutes. Elle retire les indicatifs et codes transpondeur, puis remplace chaque adresse OACI par un pseudonyme propre à l’export. Le fichier `data/processed/sample/traffic.parquet` reste local. Les trajectoires peuvent permettre une réidentification. La commande refuse d’écraser un export ou de produire un fichier de 20 Mo ou plus. Pour le rejouer, utilise `uv run --extra ml sepwatch serve --replay data/processed/sample`.

### Reproduire le GRU sur CPU

Après avoir construit le dataset synthétique des neuf jours, depuis `backend/`, lance `uv run --extra ml --with torch==2.15.0 python train_gru.py`. Le script utilise le découpage de `models/gbm/meta.json` et vérifie les effectifs et les erreurs CV de `docs/evaluation.json`. Il exporte `data/processed/gru.pt`, `gru.npz` et `gru.json`. Le modèle reçoit cinq vecteurs de 20 variables par piste, du plus ancien au plus récent, et renvoie dix triplets de corrections en mètres (longitudinale, latérale et verticale). Les variables et horizons figurent dans le JSON. [Comparaison](docs/EVALUATION.md#gru-et-lightgbm-sur-les-mêmes-pistes).

## Pipeline ML

```bash
cd backend
for i in 1 2 3 4 5 6 7 8 9; do
  uv run sepwatch simulate --out "data/processed/sim/day$i" --seed "$i" --hours 2 --conflicts 24
done
uv run sepwatch ml build-dataset data/processed/sim/day[1-9]
uv run --extra ml sepwatch ml train-compact --train-days day1,day2,day3,day4,day5,day6 --val-days day7
uv run --extra ml sepwatch ml evaluate data/processed/sim/day8 data/processed/sim/day9 \
  --model data/processed/compact-model/gbm --gru ../models/gru.npz \
  --out data/processed/compact-report/evaluation.json
uv run --extra ml sepwatch ml benchmark-compact --model data/processed/compact-model
```

Pour reproduire les résultats de référence, utilise `--model ../models/gbm`. Les commandes `ml train` et `ml train-quantiles` réentraînent ce profil avec le même découpage. Pour injecter des rencontres dans des enregistrements réels, utilise `ml inject`, puis reconstruis le dataset à partir des journées modifiées avant l’évaluation.

`sepwatch bench` mesure la durée du cycle de 150 à 1500 avions. `docker compose --profile monitoring up` ajoute Prometheus et un tableau de bord Grafana (http://localhost:3000).

Le découpage entraînement / validation / test se fait **par jour**, pour éviter que des points d'un même vol se retrouvent des deux côtés. Les features sont calculées par **le même code** hors ligne et en ligne (testé).

## Limites

- Les résultats actuels viennent du **simulateur** inclus (trafic suisse plausible, déconflicté comme le ferait un contrôleur, avec des conflits injectés). Ils valident la méthode, pas la performance réelle. Les mêmes commandes s'appliqueront aux données OpenSky enregistrées.
- Seulement de l'ADS-B : pas de plans de vol, pas de radar, couverture incomplète à basse altitude.
- Minima de 5 NM / 1000 ft (avec une tolérance verticale de 200 ft). Des minima par zone (par exemple 3 NM en TMA) sont possibles avec un fichier GeoJSON (`SEPWATCH_ZONES_PATH`) ; le fichier fourni, `backend/data/zones/swiss_tma_demo.geojson`, contient des cercles illustratifs de 20 NM autour de Genève et de Zurich, **pas les TMA officielles**. Les résultats ci-dessus sont obtenus sans zones.

## Stack

Python 3.12 · FastAPI · numpy / scipy · pyproj · polars · LightGBM · Prometheus · React · TypeScript · MapLibre · deck.gl · Docker · GitHub Actions
