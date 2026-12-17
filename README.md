# SepWatch

[![CI](https://github.com/Trofymov-Pavlo/sepwatch/actions/workflows/ci.yml/badge.svg)](https://github.com/Trofymov-Pavlo/sepwatch/actions/workflows/ci.yml)

*[English version](README.en.md)*

**Détection de conflits aériens en temps réel au-dessus de la Suisse, avec prédiction de trajectoire par machine learning.**

SepWatch suit les avions à partir des données ADS-B (OpenSky Network) et prédit leurs trajectoires. Il alerte quand deux avions vont passer sous les minima de séparation (5 NM et 1000 ft), de 0 à 2 minutes à l'avance (STCA) et de 2 à 10 minutes (MTCD). Un modèle LightGBM corrige l'extrapolation linéaire et réduit les fausses alertes.

> Projet personnel à but d'apprentissage. **Aucun usage opérationnel.**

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
- **Incertitude** : des modèles quantiles (p10/p90), calibrés par une correction conforme (couverture mesurée : 79–80 % pour 80 % visés), donnent un couloir d'incertitude affiché sur l'écran.
- **Probabilité de conflit** : Monte-Carlo sur les trajectoires incertaines (200 tirages par paire, tirages communs pour un rejeu déterministe), avec alerte au-dessus d'un seuil.
- **Détection** : pré-filtre KD-tree, puis calcul **exact** de la perte de séparation entre deux échantillons (inégalité quadratique à l'horizontale, linéaire à la verticale). Aucun conflit n'est manqué entre deux pas de temps.
- **Alertes** : confirmation sur 2 cycles et résolution sur 3, pour éviter le clignotement. Passage de MTCD à STCA dans la même alerte, acquittement, et vérité terrain calculée après coup (vraie ou fausse alerte).
- **Replay** : le mode live et le mode replay passent par exactement le même pipeline. On peut faire une démo à toute heure et évaluer dans les conditions réelles.
- **Interface** : React, MapLibre et deck.gl ; leader lines, étiquettes, liens de conflit, point de CPA, liste des alertes, barre de replay, choix du prédicteur à chaud, et superposition des trajectoires prévues par deux prédicteurs pour un avion sélectionné (trait plein et pointillés, écart à 2 et 5 min). Une page de statistiques montre les avions suivis, les paires en alerte et le devenir des alertes par prédicteur.

Architecture complète : [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Backlog : [docs/BACKLOG.md](docs/BACKLOG.md).

## Lancer la démo

**Avec Docker** (mode replay, aucun compte nécessaire) :

```bash
docker compose up --build
# puis http://localhost:8080
```

**En développement** :

```bash
cd backend && uv sync --extra ml && uv run sepwatch serve --replay data/sample
cd web && npm install && npm run dev        # http://localhost:5173
```

Le GIF ci-dessus se régénère avec `uv run scripts/record_demo.py` (demande Google Chrome et `npm install` dans `web/`).

## Données réelles (OpenSky)

1. Crée un client API dans ton compte OpenSky, puis copie `.env.example` en `backend/.env` et remplis-le.
2. Enregistre le trafic (laisse tourner plusieurs jours) :
   ```bash
   cd backend && uv run sepwatch record        # data/raw/date=.../hour=.../*.parquet
   ```
3. En direct : `uv run sepwatch serve --mode live`.

## Pipeline ML

```bash
cd backend
uv run sepwatch simulate --out data/processed/sim/day1 --seed 1   # ou des journées OpenSky
uv run sepwatch ml build-dataset data/processed/sim/day*
uv run sepwatch ml train --train-days day1,...,day6 --val-days day7
uv run sepwatch ml train-quantiles --train-days day1,...,day6 --val-days day7
uv run sepwatch ml evaluate data/processed/sim/day8 data/processed/sim/day9
# conflits injectés en décalant des vols enregistrés (à utiliser sur les données réelles)
uv run sepwatch ml inject data/raw/date=2026-12-20 data/raw/date=2026-12-21
uv run sepwatch ml evaluate data/processed/injected/date=2026-12-20 data/processed/injected/date=2026-12-21
```

`sepwatch bench` mesure la durée du cycle de 150 à 1500 avions. `docker compose --profile monitoring up` ajoute Prometheus et un tableau de bord Grafana (http://localhost:3000).

Le découpage entraînement / validation / test se fait **par jour**, pour éviter que des points d'un même vol se retrouvent des deux côtés. Les features sont calculées par **le même code** hors ligne et en ligne (testé).

## Limites

- Les résultats actuels viennent du **simulateur** inclus (trafic suisse plausible, déconflicté comme le ferait un contrôleur, avec des conflits injectés). Ils valident la méthode, pas la performance réelle. Les mêmes commandes s'appliqueront aux données OpenSky enregistrées.
- Seulement de l'ADS-B : pas de plans de vol, pas de radar, couverture incomplète à basse altitude.
- Minima de 5 NM / 1000 ft (avec une tolérance verticale de 200 ft). Des minima par zone (par exemple 3 NM en TMA) sont possibles avec un fichier GeoJSON (`SEPWATCH_ZONES_PATH`) ; le fichier fourni, `backend/data/zones/swiss_tma_demo.geojson`, contient des cercles illustratifs de 20 NM autour de Genève et de Zurich, **pas les TMA officielles**. Les résultats ci-dessus sont obtenus sans zones.

## Stack

Python 3.12 · FastAPI · numpy / scipy · pyproj · polars · LightGBM · Prometheus · React · TypeScript · MapLibre · deck.gl · Docker · GitHub Actions
