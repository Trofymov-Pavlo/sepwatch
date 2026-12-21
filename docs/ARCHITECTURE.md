# SepWatch — Architecture

> Ce document présente les objectifs de conception. Le [guide de lancement](../README.md) décrit la version livrée. Elle rejoue deux heures de trafic synthétique avec LightGBM par défaut. La collecte OpenSky et l’archivage TimescaleDB sont optionnels. Les [résultats mesurés](EVALUATION.md) portent sur deux journées synthétiques de test.

---

## 1. Objectifs et contraintes

### Objectifs
| # | Objectif | Mesure de succès |
|---|----------|------------------|
| O1 | Afficher le trafic réel au-dessus de la Suisse comme un écran radar | Pistes à jour toutes les ≤ 15 s, latence pipeline < 1 s |
| O2 | Détecter les pertes de séparation futures (conflits) | Alerte quand la séparation prévue est < 5 NM **et** < 1000 ft dans l'horizon |
| O3 | Prédire les trajectoires mieux qu'une extrapolation linéaire | Erreur horizontale à 5 min réduite d'au moins 20–30 % |
| O4 | Réduire les fausses alertes grâce au ML | Comparer les fausses alertes par heure à rappel égal avec la vitesse constante |
| O5 | Pouvoir faire une démo à tout moment | Mode « replay » d'une journée enregistrée, à vitesse ×1 à ×60 |

### Contraintes
- **OpenSky API** : 4000 crédits/jour pour un compte enregistré (400 en anonyme). Une requête `/states/all` sur une zone < 25 deg² coûte 1 crédit. La boîte englobante de la Suisse fait environ 10 deg², donc 1 crédit par requête.
  → 4000 requêtes/jour ≈ **1 requête toutes les 22 s sur 24 h**, ou **toutes les 10 s pendant environ 11 h**. Il faut donc un poller avec un **budget de crédits** (voir §4.1).
- **Authentification OAuth2** (client credentials) obligatoire pour les nouveaux comptes : l'authentification basique n'est plus acceptée.
- Les conflits réels sont **très rares** dans les données (le contrôle aérien fait bien son travail). Il faut donc des **conflits synthétiques** pour l'évaluation (voir §6.4).
- Il s'agit d'un projet personnel, pas d'un système certifié : le README doit le dire clairement (aucun usage opérationnel).

---

## 2. Vue d'ensemble

```mermaid
flowchart LR
    subgraph Sources
        OS[OpenSky REST API<br/>/states/all]
        RP[Replay<br/>fichiers Parquet]
    end

    subgraph Backend["Backend Python (asyncio, un seul process)"]
        SRC[TrafficSource<br/>live / replay]
        TRK[Tracker<br/>filtre de Kalman]
        PRED[Predictor<br/>linéaire / CTRV / ML]
        CD[Conflict Detector<br/>STCA + MTCD]
        AM[Alert Manager<br/>cycle de vie + hystérésis]
        BUS((Snapshot<br/>par cycle))
        API[FastAPI<br/>REST + WebSocket]
    end

    subgraph Stockage
        TS[(PostgreSQL<br/>+ TimescaleDB)]
        PQ[(Parquet<br/>datasets ML)]
        MR[(Modèles<br/>.txt / .pt)]
    end

    subgraph Offline["Pipeline ML (offline)"]
        DS[Dataset builder]
        TR[Training]
        EV[Évaluation<br/>+ rapport]
    end

    UI[Frontend React<br/>écran radar]

    OS --> SRC
    RP --> SRC
    SRC --> TRK --> PRED --> CD --> AM --> BUS
    BUS --> API --> UI
    BUS --> TS
    TS --> PQ --> DS --> TR --> MR
    MR --> PRED
    PQ --> RP
    TR --> EV
```

**Choix structurant** : la source *live* et la source *replay* exposent la même interface (`TrafficSource`).
Tout le reste du pipeline est identique dans les deux modes. C'est ce qui permet :
- de faire une démo à n'importe quelle heure ;
- d'évaluer le ML exactement dans les conditions du système réel ;
- de tester le pipeline de bout en bout de façon déterministe.

---

## 3. Le cycle de traitement

Chaque cycle (toutes les N secondes en live, à vitesse accélérée en replay) :

```
1. source.next_batch()          -> list[StateVector]           (positions brutes)
2. tracker.update(batch, t)     -> list[Track]                 (pistes lissées, vitesses ENU)
3. predictor.predict(tracks)    -> dict[track_id, Trajectory]  (positions à t+15 s ... t+10 min, avec incertitude)
4. detector.detect(trajs)       -> list[ConflictCandidate]     (paires < minima dans l'horizon)
5. alert_manager.update(cands)  -> list[Alert]                 (NEW / ONGOING / RESOLVED)
6. snapshot = Snapshot(t, tracks, trajs, alerts, stats)
7. broadcaster.publish(snapshot)   -> WebSocket clients
8. recorder.write(snapshot)        -> TimescaleDB (asynchrone, non bloquant)
```

Budget de latence visé : **< 1 s** pour 300 à 500 avions, en pratique < 200 ms avec numpy vectorisé.

---

## 4. Composants

### 4.1 Ingestion — `sepwatch.ingest`

| Élément | Rôle |
|---------|------|
| `TrafficSource` (Protocol) | `async def next_batch() -> Batch`, `mode: live \| replay` |
| `OpenSkySource` | Appelle `/states/all?lamin=45.8&lomin=5.9&lamax=47.9&lomax=10.6` |
| `TokenProvider` | Récupère le token OAuth2 (`grant_type=client_credentials`), le met en cache et le rafraîchit avant expiration |
| `CreditBudget` | Calcule l'intervalle de polling à partir du crédit restant et de la plage horaire (plus serré en heures de pointe 06–20 h locales, plus large la nuit) |
| `ReplaySource` | Lit des fichiers Parquet triés par temps. Contrôles : vitesse (×1…×60), pause, saut à une heure |
| `StateVector` | Dataclass normalisée : `icao24, callsign, t, lat, lon, baro_alt_m, geo_alt_m, gs_ms, track_deg, vrate_ms, on_ground, squawk, last_contact` |

Gestion des erreurs :
- HTTP 429 → on attend `X-Rate-Limit-Retry-After-Seconds` puis on reprend ;
- 5xx / timeout → backoff exponentiel plafonné ;
- la source n'arrête jamais le pipeline : un cycle sans données n'est qu'un cycle vide.

Nettoyage :
- on écarte les positions trop vieilles (`now - last_contact > 30 s`) ;
- on écarte les sauts impossibles (vitesse implicite > 1200 kt) ;
- on écarte les avions `on_ground` (mais on les garde pour l'affichage des aéroports en option).

### 4.2 Référentiel géographique — `sepwatch.geo`
- Projection **WGS84 → Swiss LV95 (EPSG:2056)** via `pyproj` : un plan métrique local, précis sur toute la Suisse, et un clin d'œil apprécié par un employeur suisse.
- Fonctions vectorisées : distance horizontale (NM), séparation verticale (ft), cap, conversions d'unités (m↔ft, m/s↔kt, NM).
- Séparation verticale basée sur l'**altitude barométrique**, comme les niveaux de vol (`geo_alt` sert de secours).

### 4.3 Tracking — `sepwatch.tracking`
- Une piste par `icao24`.
- **Filtre de Kalman** à vitesse constante en 3D sur (x, y, z) LV95. État `[x, y, z, vx, vy, vz]`.
  Il lisse le bruit ADS-B et donne des vitesses propres, avec leur covariance, au prédicteur.
- Cycle de vie d'une piste :
  - `TENTATIVE` (1 mesure) ;
  - `CONFIRMED` (≥ 3 mesures cohérentes) ;
  - `COASTING` (plus de mesure depuis 20 s, on extrapole) ;
  - `DROPPED` (plus de mesure depuis 60 s).
- Historique glissant des 10 dernières minutes par piste, utilisé pour les features ML et pour les traînées à l'écran.
- Classification de la **phase de vol** : `CLIMB / CRUISE / DESCENT / LEVEL_LOW`, par règles sur le taux vertical et l'altitude.

### 4.4 Prédiction — `sepwatch.prediction`
Interface commune :
```python
class Predictor(Protocol):
    name: str
    def predict(self, tracks: list[Track], horizons_s: np.ndarray) -> TrajectoryBatch: ...
    # TrajectoryBatch: positions (N, H, 3) + incertitude (N, H, 3) en sigma ou quantiles
```
| Prédicteur | Description | Rôle |
|------------|-------------|------|
| `ConstantVelocityPredictor` | Extrapolation linéaire de l'état Kalman | **Baseline**, c'est ce que font beaucoup de STCA simples |
| `ConstantTurnPredictor` (CTRV) | Vitesse et taux de virage constants | Baseline plus forte, gère les virages en cours |
| `GBMPredictor` | LightGBM, un modèle par horizon et par axe, qui prédit le **résidu** par rapport à CV | Premier modèle ML, rapide et explicable |
| `SequencePredictor` | GRU ou petit Transformer sur les 2–5 dernières minutes, sortie multi-horizon | Modèle avancé |
| `Quantile*` | Même chose en régression quantile (p10/p50/p90) | Donne une **incertitude**, utilisée pour la probabilité de conflit |

Horizons : `15, 30, 60, 90, 120, 180, 240, 300, 420, 600 s`.
Le prédicteur se choisit par configuration et peut être changé à chaud depuis l'UI pour la comparaison en direct.

### 4.5 Détection de conflits — `sepwatch.conflict`
Définitions (configurables, valeurs par défaut en route) :
- **Minima de séparation** : 5 NM horizontal **ou** 1000 ft vertical. Un conflit, c'est quand *les deux* sont violés en même temps. 3 NM en TMA, en option : des polygones GeoJSON (`SEPWATCH_ZONES_PATH`, propriété `sep_h_nm`) donnent un minimum propre à chaque zone. Pour une paire, c'est le minimum de la zone où se produit l'approche maximale prévue ; les zones qui se recouvrent donnent le plus petit minimum, et hors zone c'est 5 NM.
- **STCA** (Short-Term Conflict Alert) : horizon 0–2 min, sévérité haute.
- **MTCD** (Medium-Term Conflict Detection) : horizon 2–10 min, information de planification.

Algorithme par cycle :
1. **Pré-filtre** : grille spatiale ou `scipy.spatial.cKDTree` sur les positions actuelles. On ne garde que les paires à moins de `(v1+v2)·horizon + marge` et dont les plages d'altitude prévues se recouvrent. Cela évite le O(n²) complet.
2. Pour chaque paire candidate, sur la trajectoire prévue (N, H, 3), on calcule le **CPA** (Closest Point of Approach) : distance horizontale minimale, séparation verticale à ce moment, et **temps avant perte de séparation** (`t_LoS`).
3. Si un modèle probabiliste est actif, on calcule une **probabilité de conflit** par Monte-Carlo sur les quantiles ou par approximation gaussienne. On alerte si `P > seuil`.
4. Sortie : `ConflictCandidate(pair, t_cpa, d_h_min_nm, d_v_at_cpa_ft, t_los, prob, level=STCA|MTCD)`.

### 4.6 Gestion des alertes — `sepwatch.alerts`
- **Hystérésis** : une alerte devient `NEW` seulement après **k cycles consécutifs** (k=2 par défaut), pour éviter le clignotement. Elle passe `RESOLVED` après m cycles sans détection.
- États : `NEW → ONGOING → RESOLVED`, avec possibilité d'acquittement par l'opérateur (`ACKNOWLEDGED`).
- Chaque alerte est persistée avec son historique : première détection, `t_los` initial, CPA observé réel, ce qui permet de savoir a posteriori si c'était une vraie ou une fausse alerte.

### 4.7 API — `sepwatch.api` (FastAPI)
| Endpoint | Type | Description |
|----------|------|-------------|
| `/ws/traffic` | WebSocket | Pousse un `Snapshot` par cycle (pistes, trajectoires prévues, alertes, stats) |
| `GET /api/alerts?from&to&level` | REST | Historique des alertes |
| `POST /api/alerts/{id}/ack` | REST | Acquitter une alerte |
| `GET /api/tracks/{icao24}/history` | REST | Trajectoire passée d'un avion |
| `GET /api/tracks/{icao24}/predictions?names=cv&names=gbm` | REST | Trajectoire prévue d'un avion avec plusieurs prédicteurs (superposition, SW-078) |
| `GET /api/replay/sessions` | REST | Journées enregistrées disponibles |
| `POST /api/replay/control` | REST | Lecture, pause, vitesse, saut temporel |
| `POST /api/predictor` | REST | Changer de prédicteur à chaud |
| `GET /api/zones` | REST | Zones à minimum propre (SW-056), pour l'affichage |
| `GET /api/stats` | REST | Nombre de pistes, latence du cycle, crédits OpenSky restants |
| `GET /health`, `GET /metrics` | REST | Santé et métriques Prometheus |

Format WebSocket : JSON compact (ou MessagePack en option), versionné par un champ `schema_version`.

### 4.8 Frontend — `web/`
- **React + TypeScript + Vite**, carte **MapLibre GL** avec couches **deck.gl**.
- Look « écran radar » : fond sombre, symboles avion orientés, **ligne de vitesse** (leader line à 1/2/5 min), **étiquette** (callsign, FL, vitesse sol, tendance ↑↓), traînée historique.
- Mise en évidence des paires en conflit : lien entre les deux avions, couleur selon le niveau (STCA rouge, MTCD orange), point de CPA prévu affiché.
- Panneau latéral : liste des alertes triée par `t_los`, détail d'une alerte, bouton d'acquittement.
- Barre de replay : timeline, vitesse, pause, sélection de la journée.
- Filtres : plage de niveaux de vol, masquer le trafic bas, recherche par callsign.
- Fonds de carte : frontières, aéroports (LSGG, LSZH, LSZB…), éventuellement les secteurs de contrôle en GeoJSON s'ils sont trouvables en données ouvertes.

### 4.9 Stockage
**PostgreSQL 16 + TimescaleDB** (via Docker) :
| Table | Type | Contenu |
|-------|------|---------|
| `state_vectors` | hypertable (t) | Données brutes reçues, rétention de 90 jours, compression après 7 jours |
| `tracks` | table | Métadonnées par vol (icao24, callsign, première et dernière vue, phase) |
| `alerts` | table | Alertes et leur cycle de vie |
| `alert_events` | hypertable | Évolution de chaque alerte cycle par cycle |
| `model_runs` | table | Modèles entraînés, métriques, chemin de l'artefact |

Export **Parquet** quotidien (partitionné `date=YYYY-MM-DD/`), utilisé à la fois par le replay et par le pipeline ML.

### 4.10 Pipeline ML (offline) — `sepwatch.ml`
Voir §6.

---

## 5. Stack technique

| Couche | Choix | Pourquoi |
|--------|-------|----------|
| Langage backend | Python 3.12 | Écosystème data et ML |
| Gestion des dépendances | `uv` | Rapide, lockfile reproductible |
| Async / HTTP | `asyncio`, `httpx` | Polling et WebSocket dans le même process |
| API | FastAPI + Pydantic v2 | Typage, OpenAPI généré automatiquement |
| Calcul | numpy, scipy, pyproj | Vectorisation, KD-tree, projection LV95 |
| Données | polars, pyarrow | Datasets Parquet rapides |
| ML | LightGBM, PyTorch | GBM pour la baseline ML, GRU/Transformer pour l'avancé |
| Suivi des expériences | MLflow (local) | Traçabilité des runs, un plus sur le CV |
| Base | PostgreSQL + TimescaleDB | Séries temporelles, SQL standard |
| Frontend | React, TypeScript, Vite, MapLibre, deck.gl | Rendu WebGL fluide pour des centaines d'objets |
| Qualité | ruff, mypy, pytest, hypothesis, Vitest | Lint, typage, tests (y compris par propriétés sur la géométrie) |
| CI | GitHub Actions | Lint, tests, build à chaque push |
| Déploiement | Docker Compose, VPS ou Fly.io | Démo en ligne |
| Observabilité | Prometheus `/metrics`, logs JSON structurés | Latence par étape du cycle, crédits restants |

---

## 6. Machine learning — méthodologie

### 6.1 Données
- Enregistrement continu par le poller (2 à 4 semaines minimum). C'est **la première chose à lancer**, parce que le dataset se construit pendant qu'on code le reste.
- Compléments possibles : la bibliothèque Python `traffic` (données d'exemple, outils de trajectoire) et l'accès historique OpenSky (base Trino), sur demande pour la recherche, sans garantie.

### 6.2 Construction du dataset
- Pour chaque piste et chaque instant `t` (échantillonné toutes les 30 s) :
  - **features** : état Kalman (position, vitesse, taux vertical), historique sur 2–5 min (Δcap, Δvitesse, taux de virage), phase de vol, altitude, distance et relèvement vers l'aéroport majeur le plus proche, heure, position dans la zone ;
  - **cibles** : position réelle à `t+h` pour chaque horizon, exprimée comme **résidu par rapport à l'extrapolation linéaire**. C'est plus facile à apprendre et le gain est directement mesurable.
- **Découpage par jour** (train / validation / test sur des journées différentes), pour éviter la fuite d'information entre points d'un même vol.

### 6.3 Métriques de trajectoire
- Erreur horizontale (NM) et verticale (ft) par horizon : médiane, p95.
- ADE / FDE (erreur moyenne et erreur finale de déplacement).
- Ventilation par phase de vol : c'est en montée, en descente et en virage que le ML doit le plus gagner.
- Pour les modèles quantiles : **calibration** (couverture réelle de l'intervalle p10–p90 ≈ 80 %).

### 6.4 Métriques de conflit (le cœur du projet)
On rejoue les journées de test avec chaque prédicteur et on compare les alertes émises à la **vérité terrain** : la séparation réellement observée ensuite.

- **Vrai conflit** : la séparation réelle passe sous les minima dans l'horizon.
- Comme les vrais conflits sont rares, deux compléments :
  1. des **seuils élargis** (par exemple 10 NM / 2000 ft, « événements de proximité ») pour avoir assez d'exemples ;
  2. l'**injection de conflits synthétiques** : on décale dans le temps une trajectoire réelle pour qu'elle croise une autre trajectoire réelle. Les manœuvres restent réalistes et on contrôle la vérité terrain.
- Métriques :
  - précision, rappel ;
  - **taux de fausses alertes par heure** ;
  - **délai d'anticipation** (temps entre la première alerte et la perte de séparation) ;
  - courbe précision/rappel en faisant varier le seuil de probabilité.
- **Résultat sur le test synthétique** — À rappel égal, le modèle GBM nominal produit 24 % de fausses alertes en moins que la vitesse constante, avec un préavis médian de 510 s. [Protocole et résultats](EVALUATION.md).

### 6.5 Mise en production du modèle
- Artefacts versionnés dans `models/` avec un fichier `model_card.md` (données, métriques, limites).
- Chargement au démarrage selon la configuration. Si le modèle est absent ou corrompu, retour automatique à CTRV.
- Temps d'inférence surveillé : il ne doit pas dépasser 30 % du budget du cycle.

---

## 7. Organisation du dépôt

```
skysoft/                      (dépôt « sepwatch »)
├── README.md                 pitch, GIF de démo, résultats, lancement rapide
├── README.en.md              la même chose en anglais
├── docker-compose.yml        db, backend, frontend
├── .github/workflows/ci.yml
├── docs/
│   ├── ARCHITECTURE.md       ce document
│   ├── BACKLOG.md
│   ├── EVALUATION.md         résultats ML détaillés (généré)
│   ├── EVALUATION.en.md      la même chose en anglais (généré)
│   └── adr/                  décisions d'architecture (ADR)
├── backend/
│   ├── pyproject.toml
│   ├── src/sepwatch/
│   │   ├── config.py
│   │   ├── models.py         StateVector, Track, Trajectory, Alert, Snapshot
│   │   ├── ingest/           opensky.py, replay.py, budget.py, auth.py
│   │   ├── geo/              projection.py, units.py
│   │   ├── tracking/         kalman.py, tracker.py, phase.py
│   │   ├── prediction/       base.py, cv.py, ctrv.py, gbm.py, sequence.py
│   │   ├── conflict/         prefilter.py, cpa.py, detector.py, probability.py
│   │   ├── alerts/           manager.py
│   │   ├── storage/          db.py, recorder.py, export.py
│   │   ├── pipeline.py       orchestration du cycle
│   │   ├── api/              app.py, ws.py, routes/
│   │   └── ml/               dataset.py, synth.py, train_gbm.py, train_seq.py, evaluate.py
│   ├── migrations/           SQL TimescaleDB
│   └── tests/
├── web/
│   ├── package.json
│   └── src/                  map/, panels/, replay/, ws/, types/
├── models/                   artefacts et model cards
└── notebooks/                EDA, analyse des erreurs
```

---

## 8. Décisions d'architecture (résumé des ADR)

| ADR | Décision | Alternative écartée | Raison |
|-----|----------|---------------------|--------|
| 001 | Un seul process asyncio pour tout le pipeline temps réel | Microservices et bus Kafka | Le volume (≤ 500 avions, 1 cycle / 10 s) ne le justifie pas. Plus simple à déboguer et à déployer. L'interface `TrafficSource` permet de découper plus tard |
| 002 | Même pipeline pour le live et le replay | Scripts de replay séparés | Démo, évaluation et tests dans les conditions réelles |
| 003 | Projection LV95 | Calculs en haversine sur WGS84 | Plan métrique exact sur la zone et calculs vectoriels simples |
| 004 | ML qui prédit un résidu par rapport à l'extrapolation linéaire | Prédire la position absolue | Apprentissage plus stable, gain mesurable, retour à la baseline naturel |
| 005 | TimescaleDB + Parquet | MongoDB, InfluxDB | SQL standard pour l'opérationnel, Parquet pour l'analytique et le ML |
| 006 | Hystérésis sur les alertes | Alertes brutes à chaque cycle | Les vrais systèmes STCA font pareil : une alerte qui clignote est inutilisable pour un contrôleur |

---

## 9. Écarts entre le plan et l'implémentation

| Sujet | Plan initial | Implémentation | Raison |
|-------|-------------|----------------|--------|
| Cycle de vie des pistes | COASTING après 20 s, DROPPED après 60 s | 30 s / 90 s | En live, les appels OpenSky peuvent être espacés de ~22 s la nuit |
| Séparation verticale | < 1000 ft | < 800 ft (1000 ft moins une tolérance de 200 ft) | Les niveaux adjacents sont espacés de 1000 ft pile et l'altitude est arrondie à 25 ft : un test strict alertait à chaque croisement légal |
| Modèle GBM | Un modèle par horizon et par axe | Un modèle par axe, l'horizon est une feature, cible = résidu / horizon | 3 modèles au lieu de 30, interpolation naturelle entre horizons, tous les horizons pèsent pareil |
| Stockage | TimescaleDB | Parquet (enregistreur, replay, ML) ; historique des alertes en mémoire | TimescaleDB reporté (SW-061) : rien ne l'exige encore pour la démo |
| Données de démo | Extrait réel OpenSky | Simulateur de trafic suisse (`sepwatch simulate`) avec déconfliction façon ATC et conflits injectés | Pas encore de données réelles enregistrées |

---

## 10. Hors périmètre (assumé)
- Tout usage opérationnel ou certifié (pas de conformité ED-109/DO-278, pas d'exigences SWAL).
- Fusion multi-capteurs (radar primaire ou secondaire) : uniquement de l'ADS-B.
- Résolution de conflits (proposer des manœuvres) : c'est une piste d'extension, pas l'objectif.
