# SepWatch — Backlog

> Référence d'architecture : [ARCHITECTURE.md](ARCHITECTURE.md)

## État d'avancement (18/12/2026)

| État | Stories |
|------|---------|
| ✅ Fait | SW-001 à SW-006, SW-010 à SW-015, SW-020 à SW-022, SW-030 à SW-033, SW-040 à SW-043, SW-050 à SW-056, SW-060, SW-063 à SW-066, SW-070 à SW-07A, SW-080 à SW-082, SW-090 à SW-100, SW-111 à SW-114 |
| 🟡 Partiel | SW-016 (extraction, pseudonymisation et replay testés, données OpenSky à collecter) · SW-061 (migrations et politiques à valider sur TimescaleDB) · SW-062 (file testée, débit SQL à mesurer) · SW-101 (démo HTTPS en lecture seule configurée, URL à valider sur VPS) · SW-102 (collecte Docker et alerte ntfy implémentées, déploiement VPS à valider) · SW-110 (GIF fait sur trafic synthétique, pas encore en live) |
| ⬜ À faire | Aucun ticket entièrement vierge. Les validations restantes figurent ci-dessus. |

SW-096 (`sepwatch ml inject`) est validé sur du trafic synthétique : 500 conflits et 500 quasi-conflits demandent environ 5 jours de 2 h. Les vols décalés ne sont plus déconflictés entre eux, ce qui ajoute des conflits non prévus ; la vérité terrain, calculée sur les positions, les compte correctement.

**Prochaine étape critique** : créer les identifiants OpenSky et lancer `sepwatch record` pour accumuler des données réelles.

---

## Conventions

- **ID** : `SW-xxx`. Les stories sont regroupées par **epic** (`E0` à `E11`).
- **Priorité** :
  - **P0** = MVP, indispensable pour la candidature ;
  - **P1** = ce qui rend le projet fort ;
  - **P2** = bonus si le temps le permet.
- **Taille** : **S** ≈ ½ jour · **M** ≈ 1 jour · **L** ≈ 2–3 jours.
- **Dépendances** : stories à terminer avant.
- Chaque story a des **critères d'acceptation (CA)** vérifiables.

### Definition of Done (toutes les stories)
1. Code typé (mypy strict sur `backend/src`), ruff sans erreur.
2. Tests unitaires pour la logique (géométrie, Kalman, CPA, alertes) ; la CI passe.
3. Pas de secret dans le dépôt (identifiants OpenSky via `.env`, `.env.example` à jour).
4. Documentation mise à jour si l'interface ou le comportement change.

---

## Planning (4 semaines)

| Jalon | Semaine | Contenu | Résultat montrable |
|-------|---------|---------|--------------------|
| **M0** | J1–J2 | E0 + enregistrement OpenSky lancé | Les données s'accumulent pendant qu'on code le reste |
| **M1** | S1 | E1, E2, E3, E6 (live minimal), E7 (carte) | Trafic suisse en direct sur un écran radar |
| **M2** | S2 | E4 (baselines), E5, E8, suite E7 | Alertes de conflit visibles, replay d'une journée |
| **M3** | S3 | E9 (dataset, GBM, évaluation) | Chiffre « −X % de fausses alertes » |
| **M4** | S4 | E9 (séquentiel, quantiles), E10, E11 | Démo en ligne, README avec GIF, rapport d'évaluation |

**Charge estimée** : les P0 seuls font environ **43 jours** de travail en codant à la main, et 60 jours avec les P1.
- Le planning sur 4 semaines suppose que Claude Code écrit l'essentiel du code et que tu **relis et comprends chaque story**, puisque tu devras l'expliquer en entretien.
- Sans cette aide, compte plutôt 8 à 9 semaines pour le MVP.

**Chemin critique** : SW-003 (enregistrement) → SW-090 (dataset) → SW-092 (GBM) → SW-097 (évaluation des conflits). L'enregistrement doit démarrer dès le jour 1.

---

## E0 — Socle du projet

### SW-001 · Initialisation du dépôt — P0 · S
Créer la structure décrite dans ARCHITECTURE §7 : `backend/` (uv, pyproject, `src/sepwatch`), `web/` (Vite + React + TS), `docs/`, `models/`.
- **CA** :
  - `uv sync` puis `uv run pytest` passent sur un test vide ;
  - `npm i && npm run dev` affiche une page ;
  - `.gitignore`, `.env.example`, licence MIT.

### SW-002 · Configuration centralisée — P0 · S
`config.py` avec `pydantic-settings` : identifiants OpenSky, boîte englobante, minima de séparation, horizons, prédicteur actif, mode live ou replay, URL de la base.
- **CA** :
  - toute valeur est surchargeable par variable d'environnement ;
  - la configuration est validée au démarrage, avec un message clair en cas d'erreur.

### SW-003 · Enregistreur OpenSky autonome — P0 · M
Script `sepwatch record` qui interroge OpenSky en continu et écrit en Parquet par heure, **sans dépendre du reste du projet**. Il démarre dès J1 pour construire le dataset.
- **Dépend de** : SW-010, SW-011.
- **CA** :
  - il tourne 24 h sans intervention (relance automatique sur erreur) ;
  - fichiers `data/raw/date=YYYY-MM-DD/hour=HH.parquet` ;
  - il respecte le budget de crédits (SW-012) ;
  - il s'installe comme service (systemd, launchd ou conteneur) sur un VPS ou un Raspberry Pi.

### SW-004 · Docker Compose — P0 · S
Services `db` (TimescaleDB), `backend`, `web`.
- **CA** :
  - `docker compose up` lance tout en mode replay avec un jeu de données d'exemple inclus ;
  - aucun compte OpenSky n'est nécessaire pour tester.

### SW-005 · CI GitHub Actions — P0 · S
Jobs lint (ruff, mypy, eslint), tests (pytest, vitest) et build Docker.
- **CA** :
  - badge CI dans le README ;
  - la CI échoue si la couverture de `geo/`, `conflict/` et `alerts/` passe sous 85 %.

### SW-006 · Logs structurés — P1 · S
Logs JSON avec `cycle_id`, la durée de chaque étape et le nombre de pistes.
- **CA** : niveau configurable ; un log par cycle en INFO, le détail en DEBUG.

---

## E1 — Ingestion des données

### SW-010 · Authentification OAuth2 OpenSky — P0 · S
`TokenProvider` : flux client credentials, cache du token, rafraîchissement anticipé (marge de 60 s), verrou asyncio pour éviter les rafraîchissements simultanés.
- **CA** :
  - tests avec un serveur HTTP simulé (`respx`) : token valide, expiré, refusé (401) ;
  - les secrets ne sont jamais logués.

### SW-011 · Client `/states/all` sur la Suisse — P0 · M
`OpenSkySource` : requête avec la boîte englobante (lamin 45.8, lomin 5.9, lamax 47.9, lomax 10.6), parsing en `StateVector` (dataclass typée, unités SI).
- **CA** :
  - les 17 champs OpenSky sont mappés et les champs `null` sont gérés ;
  - test sur une réponse JSON réelle enregistrée (fixture) ;
  - timeout de 10 s.

### SW-012 · Budget de crédits et polling adaptatif — P0 · M
`CreditBudget` : suit les crédits consommés sur la journée UTC et calcule l'intervalle du prochain appel. Intervalle plus court en heures de pointe (06–20 h locales), plus long la nuit, jamais au-delà du quota de 4000 crédits/jour.
- **CA** :
  - une simulation sur 24 h donne ≤ 4000 appels ;
  - le crédit restant est exposé dans `/api/stats` ;
  - intervalle minimal de 10 s.

### SW-013 · Robustesse réseau — P0 · S
- HTTP 429 → attente de `X-Rate-Limit-Retry-After-Seconds` ;
- 5xx / timeout → backoff exponentiel (1 s → 60 s max) avec jitter ;
- un cycle sans données ne casse pas le pipeline.
- **CA** : tests pour chaque cas d'erreur ; compteur d'erreurs dans les métriques.

### SW-014 · Nettoyage des données — P0 · S
Filtres :
- positions périmées (`last_contact` > 30 s) ;
- `on_ground` ;
- latitude ou longitude nulle ;
- altitude aberrante (< -300 m ou > 20 000 m) ;
- sauts impossibles (vitesse implicite > 1200 kt par rapport à la mesure précédente).
- **CA** : chaque filtre est testé ; le nombre de rejets par motif apparaît dans les logs et les métriques.

### SW-015 · Source replay — P0 · M
`ReplaySource` : lit les Parquet d'une journée, regroupe les données par instant de mesure et les restitue au rythme voulu.
- **Commandes** : play, pause, vitesse ×1/×5/×10/×30/×60, saut à une heure.
- **CA** :
  - même interface que `OpenSkySource` (le pipeline ne voit pas la différence) ;
  - le replay d'une heure à ×60 dure environ 1 minute ;
  - il est déterministe (deux replays donnent les mêmes alertes).

### SW-016 · Jeu de données d'exemple versionné — P0 · S
Extraire 2 heures de trafic dense (par exemple un matin de semaine), anonymisées si besoin, d'une taille inférieure à 20 Mo, dans `data/sample/`.
- **CA** : utilisé par Docker Compose, la CI (test de bout en bout) et la démo en ligne.

---

## E2 — Géographie et unités

### SW-020 · Projection LV95 — P0 · S
Fonctions vectorisées WGS84 ↔ LV95 (EPSG:2056) avec `pyproj`, objet `Transformer` mis en cache.
- **CA** :
  - aller-retour avec une erreur < 1 cm ;
  - test sur des points connus (par exemple l'aéroport de Genève, l'aéroport de Zurich) ;
  - 10 000 points convertis en < 5 ms.

### SW-021 · Unités et distances — P0 · S
Conversions m↔ft, m/s↔kt, m↔NM ; distance horizontale et séparation verticale vectorisées.
- **CA** : tests par propriétés (`hypothesis`) : symétrie, distance nulle sur soi-même, inégalité triangulaire.

### SW-022 · Données de référence aéronautiques — P1 · S
GeoJSON des aéroports suisses (code OACI, coordonnées) et des frontières ; secteurs ou TMA si trouvables en open data.
- **CA** : chargés par le backend (features ML) et par le frontend (fond de carte) ; source et licence documentées.

Le [GeoJSON partagé](../backend/src/sepwatch/geo/reference.geojson) est servi par `GET /api/reference`. Les coordonnées sont en degrés WGS84, longitude puis latitude. Le tracé sert uniquement de repère visuel et ne définit aucune règle de séparation.

- Frontière suisse simplifiée, extraite de [Natural Earth à 1:50 millions](https://github.com/nvkelso/natural-earth-vector/blob/master/geojson/ne_50m_admin_0_countries.geojson), entité CHE, [domaine public](https://www.naturalearthdata.com/about/terms-of-use/).
- Bâle-Mulhouse (LFSB, en France), Berne (LSZB), Lugano (LSZA) et Sion (LSGS) reprennent les coordonnées de [OurAirports](https://ourairports.com/data/) (domaine public). Ces points servent à l’affichage.
- Zurich (LSZH) et Genève (LSGG) conservent les positions et altitudes approximatives du simulateur SepWatch au commit `044f8ce` (données internes de démonstration, sans licence externe identifiée). Ce sont les deux seuls repères du modèle entraîné. Changer cette sélection demande de régénérer les données et de réentraîner le modèle.
- Les zones de démonstration de SW-056 restent séparées du fond de carte. Elles ne représentent pas les TMA officielles.

---

## E3 — Tracking

### SW-030 · Filtre de Kalman 3D — P0 · L
Filtre à vitesse constante sur `[x, y, z, vx, vy, vz]`, avec bruit de processus et de mesure paramétrables. Initialisation de la vitesse à partir de `gs` / `track` / `vrate` d'OpenSky.
- **CA** :
  - sur une trajectoire synthétique bruitée, l'erreur de position filtrée est inférieure à l'erreur brute ;
  - la vitesse estimée converge en moins de 3 mesures ;
  - les pas de temps irréguliers sont gérés.

### SW-031 · Gestionnaire de pistes — P0 · M
Association par `icao24` ; états `TENTATIVE → CONFIRMED → COASTING → DROPPED` (seuils dans ARCHITECTURE §4.3) ; historique glissant de 10 minutes.
- **CA** :
  - tests de transition d'état ;
  - seules les pistes `CONFIRMED` et `COASTING` sont envoyées au détecteur ;
  - la mémoire reste bornée sur 24 h de replay.

### SW-032 · Phase de vol — P1 · S
Classification par règles : `CLIMB` (> +500 ft/min), `DESCENT` (< -500 ft/min), `CRUISE` (≥ FL245 et en palier), `LEVEL_LOW`. Lissage sur 3 cycles.
- **CA** : test sur des vols réels annotés à la main (au moins 5).

### SW-033 · Taux de virage — P1 · S
Estimation du taux de virage (°/s) à partir de l'historique du cap, avec détection de « en virage ».
- **CA** : alimente le prédicteur CTRV et les features ML ; testé sur un virage synthétique de taux 3°/s.

---

## E4 — Prédiction de trajectoire (baselines et interface)

### SW-040 · Interface `Predictor` et `TrajectoryBatch` — P0 · S
Protocol commun. Sortie en tableaux numpy `(N, H, 3)` pour les positions et pour l'incertitude.
- **CA** : tous les prédicteurs passent la même suite de tests de contrat (formes, unités, horizons).

### SW-041 · Prédicteur vitesse constante (CV) — P0 · S
Extrapolation linéaire de l'état Kalman.
- **CA** : erreur nulle sur une trajectoire rectiligne synthétique ; 500 pistes × 10 horizons en < 5 ms.

### SW-042 · Prédicteur CTRV — P1 · M
Vitesse et taux de virage constants, avec taux vertical constant borné (pas de prédiction sous le sol ni au-delà de FL450).
- **CA** : erreur < 0,1 NM à 2 min sur un virage synthétique où CV se trompe de plus de 1 NM.

### SW-043 · Changement de prédicteur à chaud — P1 · S
On change le prédicteur actif via l'API sans redémarrer le pipeline.
- **CA** : le changement prend effet au cycle suivant ; le prédicteur actif apparaît dans le snapshot.

---

## E5 — Détection de conflits et alertes

### SW-050 · Calcul du CPA — P0 · M
Pour une paire de trajectoires prévues : distance horizontale minimale, instant du minimum, séparation verticale à cet instant, et `t_LoS` (premier instant où les deux minima sont violés). Interpolation linéaire entre les horizons.
- **CA** : tests géométriques :
  - face à face ;
  - routes convergentes à 90° ;
  - parallèles à 4 NM ;
  - même route avec 2000 ft d'écart (pas de conflit) ;
  - croisement en montée.

### SW-051 · Pré-filtre spatial — P0 · M
KD-tree (`scipy.spatial.cKDTree`) sur les positions actuelles, rayon `(v1+v2)·horizon + 5 NM`, et filtre sur le recouvrement des plages d'altitude prévues.
- **CA** :
  - même résultat que la force brute sur 1000 configurations aléatoires ;
  - au moins 10 fois plus rapide que la force brute pour 500 avions.

### SW-052 · Détecteur STCA / MTCD — P0 · M
Applique les minima configurables (5 NM / 1000 ft par défaut, option 3 NM en TMA) et classe chaque conflit : STCA si `t_LoS ≤ 120 s`, MTCD si `120 s < t_LoS ≤ 600 s`.
- **CA** :
  - un conflit synthétique injecté est détecté dans les deux modes ;
  - aucune alerte entre un avion et lui-même ni entre pistes `DROPPED` ;
  - temps de détection < 100 ms pour 500 avions.

### SW-053 · Gestionnaire d'alertes avec hystérésis — P0 · M
États `NEW → ONGOING → RESOLVED` (et `ACKNOWLEDGED`). Confirmation après k=2 cycles, résolution après m=3 cycles sans détection. Identifiant d'alerte stable par paire et par épisode.
- **CA** :
  - un conflit qui clignote (détecté un cycle sur deux) ne produit pas de suite d'alertes ;
  - les transitions sont testées ;
  - la sévérité peut passer de MTCD à STCA dans la même alerte.

### SW-054 · Vérité terrain a posteriori — P1 · M
À la résolution d'une alerte, on calcule la séparation minimale **réellement** observée et on classe l'alerte en `TRUE_CONFLICT`, `NEAR` ou `FALSE_ALERT`.
- **CA** : champ `outcome` persisté ; statistiques par jour dans `/api/stats`.

### SW-055 · Probabilité de conflit — P1 · L
Avec un prédicteur probabiliste (SW-095) : P(conflit) par Monte-Carlo (500 tirages par paire candidate), ou par approximation gaussienne si c'est plus rapide. On alerte au-dessus d'un seuil configurable.
- **CA** : la probabilité est affichée dans l'UI ; le seuil est réglable ; la courbe précision/rappel en fonction du seuil est produite par SW-097.

### SW-056 · Seuils par zone — P2 · M
Minima différents en TMA (3 NM) et en route (5 NM), selon des polygones GeoJSON.
- **CA** : test avec une paire en TMA à 4 NM (pas d'alerte) et une paire en route à 4 NM (alerte).

---

## E6 — Pipeline temps réel, stockage et API

### SW-060 · Orchestrateur du cycle — P0 · M
`pipeline.py` : boucle asyncio qui enchaîne source → tracker → prédicteur → détecteur → alertes → snapshot, et mesure la durée de chaque étape.
- **CA** :
  - un cycle qui lève une exception est logué et la boucle continue ;
  - les durées par étape sont exposées ;
  - le même code tourne en live et en replay.

### SW-061 · Schéma TimescaleDB et migrations — P0 · M
Tables de ARCHITECTURE §4.9, hypertables, compression après 7 jours, rétention de 90 jours. Migrations SQL versionnées (Alembic ou dbmate).
- **CA** : `make migrate` est idempotent ; la base de test est créée en CI (service Postgres).

### SW-062 · Recorder asynchrone — P0 · S
Écriture des state vectors, alertes et événements par lots, dans une file séparée du cycle.
- **CA** :
  - une base lente ou coupée ne ralentit pas le cycle (file bornée, perte loguée) ;
  - débit ≥ 5000 lignes/s.

### SW-063 · Export Parquet quotidien — P1 · S
Export partitionné par date pour le replay et le ML.
- **CA** : exécution planifiée ; un export relancé ne crée pas de doublons.

Le service `daily` compacte les partitions horaires Parquet du recorder conformément à ADR 005. La source TimescaleDB reste différée.

### SW-064 · WebSocket `/ws/traffic` — P0 · M
Diffusion du snapshot à chaque cycle, avec `schema_version`. Gestion de plusieurs clients et de la déconnexion. Message initial complet à la connexion.
- **CA** :
  - 20 clients simultanés sans ralentir le cycle ;
  - schéma documenté (modèles Pydantic exportés en JSON Schema et types TS générés) ;
  - taille du message < 200 Ko pour 400 avions.

### SW-065 · API REST — P0 · M
Endpoints de ARCHITECTURE §4.7 : alertes, acquittement, historique d'une piste, contrôle du replay, prédicteur, stats, health.
- **CA** : documentation OpenAPI accessible sur `/docs` ; tests d'intégration avec `httpx.AsyncClient`.

### SW-066 · Métriques Prometheus — P2 · S
Latence par étape, nombre de pistes, alertes actives, crédits OpenSky restants, erreurs d'ingestion.
- **CA** : `/metrics` est valide ; un tableau de bord Grafana optionnel est fourni dans `deploy/`.

---

## E7 — Interface radar (frontend)

### SW-070 · Carte et fond radar — P0 · M
MapLibre avec un style sombre, centrée sur la Suisse ; frontières et aéroports (SW-022) ; échelle en NM.
- **CA** : rendu à 60 fps en navigation ; aucune clé d'API payante.

### SW-071 · Client WebSocket typé — P0 · S
Reconnexion automatique avec backoff, indicateur de connexion, types générés depuis le schéma backend.
- **CA** : une coupure du backend est signalée à l'écran et la reconnexion se fait sans recharger la page.

### SW-072 · Symboles avion et leader lines — P0 · M
Couche deck.gl : symbole orienté selon le cap, ligne de vitesse à 1, 2 ou 5 minutes (réglable), traînée historique des 2 dernières minutes.
- **CA** : 500 avions affichés sans saccade ; animation interpolée entre deux cycles.

### SW-073 · Étiquettes avion — P0 · S
Callsign, niveau de vol, vitesse sol, flèche de tendance (↑/↓/=). Placement qui évite au mieux les chevauchements.
- **CA** : l'étiquette est lisible au zoom région ; un clic ouvre la fiche de l'avion.

### SW-074 · Visualisation des conflits — P0 · M
Pour chaque alerte : segment entre les deux avions, symboles colorés (STCA rouge, MTCD orange), trajectoires prévues jusqu'au CPA, marqueur au point de CPA avec `t_LoS` et la distance minimale prévue.
- **CA** : une nouvelle alerte est visible en moins d'un cycle ; une alerte STCA clignote jusqu'à son acquittement.

### SW-075 · Panneau des alertes — P0 · M
Liste triée par `t_LoS` (callsigns, niveau, temps restant, distance prévue), avec un bouton d'acquittement. Un clic centre la carte sur la paire.
- **CA** : mise à jour en temps réel ; les alertes résolues restent grisées 30 s.

### SW-076 · Barre de replay — P0 · M
Choix de la journée, timeline, lecture et pause, vitesse, saut à une heure, affichage de l'heure simulée.
- **CA** : toutes les commandes appellent SW-065 ; l'heure affichée est cohérente avec les données.

### SW-077 · Filtres et recherche — P1 · S
Plage de niveaux de vol, masquage du trafic sous FL100, recherche par callsign ou icao24.
- **CA** : les filtres s'appliquent côté client sans latence perceptible.

### SW-078 · Comparaison de prédicteurs en direct — P1 · M
Sélecteur du prédicteur ; option qui superpose deux prédictions (par exemple CV en pointillés et ML en trait plein) pour un avion sélectionné.
- **CA** : utilisable pour enregistrer le GIF « avant/après » du README.

### SW-079 · Affichage de l'incertitude — P2 · S
Ellipse ou cône d'incertitude autour de la trajectoire prévue (quantiles p10–p90).
- **CA** : l'incertitude s'élargit avec l'horizon et se met à jour à chaque cycle.

### SW-07A · Tableau de bord des statistiques — P2 · M
Petite page avec le nombre de pistes au fil de la journée, les alertes par heure et le taux de fausses alertes par prédicteur.
- **CA** : alimenté par `/api/stats` et l'historique des alertes.

---

## E8 — Tests de bout en bout et scénarios

### SW-080 · Générateur de scénarios synthétiques — P0 · M
Module qui crée des trajectoires synthétiques paramétrables : croisement, face à face, rattrapage, croisement en montée ou en descente, faux conflit par manœuvre d'évitement.
- **CA** : chaque scénario est exporté au format Parquet de replay ; la vérité terrain est jointe.

### SW-081 · Test de bout en bout en replay — P0 · M
En CI : replay de `data/sample` avec les scénarios injectés, puis vérification des alertes attendues (ID de la paire, niveau, `t_LoS` à ±20 s près).
- **CA** : test déterministe ; durée < 60 s en CI.

### SW-082 · Test de charge — P1 · S
Replay synthétique avec 1500 avions pour vérifier que le cycle tient sous 1 s.
- **CA** : rapport de latence (p50/p95) dans `docs/EVALUATION.md`.

---

## E9 — Machine learning

### SW-090 · Constructeur de dataset — P0 · L
À partir des Parquet bruts : on rejoue le tracker et, toutes les 30 s par piste, on extrait les features et les cibles (résidus par rapport à CV pour chaque horizon). Découpage train / validation / test **par jour**.
- **CA** :
  - script reproductible (`sepwatch ml build-dataset --from --to`) ;
  - aucune fuite (un test vérifie que les jours sont disjoints) ;
  - statistiques du dataset générées (nombre de vols, répartition par phase).

### SW-091 · Analyse exploratoire — P1 · S
[Notebook](../backend/exploration.ipynb) : répartition des phases, erreurs de la baseline CV par horizon et par phase, exemples de vols où CV échoue (virages, mises en palier).
- **CA** : 3 à 5 graphiques clés, réutilisés dans le README et dans `EVALUATION.md`.

### SW-092 · Modèle LightGBM — P0 · L
Un modèle par horizon et par axe, qui prédit le résidu. Recherche d'hyperparamètres légère (Optuna, 30 essais). Suivi dans MLflow.
- **CA** :
  - réduction de l'erreur horizontale à 5 min ≥ 20 % par rapport à CV sur le jeu de test ;
  - importance des features exportée ;
  - inférence < 30 ms pour 500 avions.

Les [poids compacts](../models/compact/model_card.md) atteignent les trois critères sur le trafic synthétique. Le gain à 5 minutes est de 21,7 %. La prédiction à 500 avions prend 25,7 ms en médiane avec quantiles (médiane des p95 de 27,9 ms). Les importances sont exportées. Cette version utilise un modèle par axe avec horizon en entrée, sept essais manuels et des rapports JSON. Le suivi MLflow et la recherche Optuna du plan initial restent hors de cette réalisation.

Historique du profil de référence. Essai ciblé sur 500 avions avec quantiles, trois exécutions de 20 cycles de `sepwatch.bench.run` avec la graine par défaut. La régression linéaire directe du taux de virage remplace `numpy.polyfit` sur chaque piste. Les trois médianes de prédiction passent de 74,0 / 73,9 / 73,0 ms à 63,9 / 73,0 / 64,6 ms. Les p95 restent variables (66,6 à 126,7 ms après optimisation). Le test de charge complet dans `loadtest.json` est antérieur à cette mesure. Aucun arbre supprimé. La variante tronquée à 300 arbres ramenait le gain à 5 minutes à 18,9 % sur les jours 8 et 9.

### SW-093 · Intégration `GBMPredictor` — P0 · M
Chargement de l'artefact, construction des features en ligne à partir du tracker (**le même code** que le dataset builder), retour automatique à CTRV si le modèle manque.
- **CA** : un test vérifie que les features en ligne et hors ligne sont identiques pour un même instant.

### SW-094 · Modèle séquentiel (GRU) — P1 · L
GRU ou petit Transformer sur les 2 à 5 dernières minutes de la piste, sortie multi-horizon. Entraînement sur CPU possible (modèle < 1 M de paramètres).
- **CA** : comparaison avec GBM dans `EVALUATION.md` ; export TorchScript ou ONNX pour l'inférence.

### SW-095 · Prédiction probabiliste (quantiles) — P1 · M
Variantes quantiles (p10, p50, p90) du meilleur modèle.
- **CA** : couverture de l'intervalle p10–p90 entre 75 et 85 % sur le jeu de test ; alimente SW-055 et SW-079.

Sur le [profil compact](compact/EVALUATION.md), les 30 couples axe-horizon sont dans la cible de couverture, y compris à la verticale. La version historique garde son calibrage initial pour reproduire les résultats publiés.

### SW-096 · Injection de conflits synthétiques réalistes — P0 · M
Prendre deux vols réels du jeu de test et décaler l'un dans le temps pour que leurs trajectoires réelles se croisent sous les minima. Les manœuvres restent réalistes et la vérité terrain est connue.
- **CA** : au moins 500 conflits injectés et 500 « quasi-conflits » (séparation réelle entre 5 et 8 NM) ; script reproductible (seed).

### SW-097 · Évaluation au niveau des conflits — P0 · L
Rejoue les jours de test (réels et avec conflits injectés) avec CV, CTRV, GBM, GRU et quantiles. Pour chacun : précision, rappel, **fausses alertes par heure**, délai d'anticipation médian, courbes précision/rappel.
- **CA** :
  - un tableau comparatif généré automatiquement dans `docs/EVALUATION.md` ;
  - **le chiffre clé : réduction des fausses alertes à rappel égal par rapport à CV** ;
  - la commande `sepwatch ml evaluate` reproduit tous les résultats.

### SW-098 · Model card — P1 · S
`models/<nom>/model_card.md` : données, période, métriques, limites (par exemple pas de données de plan de vol, couverture ADS-B incomplète à basse altitude).
- **CA** : une model card pour chaque modèle intégré.

### SW-099 · Analyse des erreurs — P1 · M
Les 20 pires fausses alertes et les 20 conflits manqués, avec visualisation et explication (manœuvre imprévisible, données manquantes, etc.).
- **CA** : une section « Limites et pistes » dans `EVALUATION.md`, utile pour en parler en entretien.

---

## E10 — Déploiement et démo

### SW-100 · Images Docker de production — P0 · S
Backend multi-stage (uv), frontend statique servi par Caddy ou nginx.
- **CA** : images < 500 Mo ; démarrage < 10 s.

### SW-101 · Démo en ligne — P0 · M
Déploiement sur un petit VPS (ou Fly.io) en mode replay par défaut, avec une option live si les crédits le permettent. HTTPS, nom de domaine simple.
- **CA** :
  - l'URL publique marche sans compte ;
  - le replay boucle sur une journée intéressante ;
  - aucun identifiant n'est exposé côté client.

### SW-102 · Enregistrement continu sur serveur — P1 · S
L'enregistreur (SW-003) tourne sur le VPS en continu pour enrichir le dataset.
- **CA** : alerte simple (mail ou ntfy) si aucune donnée n'arrive pendant 1 h.

---

## E11 — Présentation (ce qui sert à décrocher le stage)

### SW-110 · README vitrine — P0 · M
Pitch en 3 lignes, **GIF de démo** (trafic live + une alerte STCA), schéma d'architecture, **tableau des résultats ML**, lancement rapide (`docker compose up`), section limites et avertissement « usage non opérationnel ».
- **CA** : un ingénieur comprend le projet en 30 secondes ; le GIF fait moins de 10 Mo.

### SW-111 · GIF et vidéo — P0 · S
GIF de 15 à 20 s pour le README ; vidéo de 2 minutes commentée (optionnelle) pour LinkedIn ou pour le contact.
- **CA** : on y voit le trafic, une alerte qui apparaît, puis la comparaison CV vs ML.

### SW-112 · ADR — P1 · S
Les 6 décisions de ARCHITECTURE §8, rédigées au format ADR dans `docs/adr/`.
- **CA** : chaque ADR donne le contexte, la décision, les alternatives et les conséquences.

### SW-113 · Fiche d'entretien — P1 · S
Une page (non publiée) avec : les 3 difficultés techniques rencontrées et leur solution, les chiffres clés, ce que je ferais avec plus de temps, et le lien avec les travaux de Skysoft-ATM (aide au contrôleur par l'IA, MTCD).
- **CA** : relue avant l'envoi de la candidature.

### SW-114 · Version anglaise — P2 · S
README et `EVALUATION.md` en anglais (ou bilingues) pour une audience internationale.
- **CA** : relu, sans traduction mot à mot.

---

## Extensions possibles (après le stage décroché)

| ID | Idée | Intérêt |
|----|------|---------|
| SW-200 | **Couche drones / U-space** : vols de drones simulés, géobarrières autour des aéroports, détection d'intrusion | Axe drones et UTM de Skysoft-ATM |
| SW-201 | Résolution de conflits : proposer une manœuvre (cap ou niveau) qui rétablit la séparation | Montre une compréhension du métier |
| SW-202 | Prédiction de l'heure d'arrivée (ETA) à LSZH et LSGG | Autre cas d'usage ML classique en ATM |
| SW-203 | Détection d'anomalies (squawk 7700, trajectoire inhabituelle, perte de signal) | Rapproche du projet NTN (détection d'anomalies) |
| SW-204 | Charge de travail par secteur : nombre d'avions et de conflits par secteur et par heure | Thème du projet A-CWP |

---

## Récapitulatif

| Epic | P0 | P1 | P2 | Total |
|------|----|----|----|-------|
| E0 Socle | 5 | 1 | 0 | 6 |
| E1 Ingestion | 7 | 0 | 0 | 7 |
| E2 Géographie | 2 | 1 | 0 | 3 |
| E3 Tracking | 2 | 2 | 0 | 4 |
| E4 Prédiction | 2 | 2 | 0 | 4 |
| E5 Conflits | 4 | 2 | 1 | 7 |
| E6 Pipeline / API | 5 | 1 | 1 | 7 |
| E7 Frontend | 7 | 2 | 2 | 11 |
| E8 Tests E2E | 2 | 1 | 0 | 3 |
| E9 ML | 5 | 5 | 0 | 10 |
| E10 Déploiement | 2 | 1 | 0 | 3 |
| E11 Présentation | 2 | 2 | 1 | 5 |
| **Total** | **45** | **20** | **5** | **70** |
