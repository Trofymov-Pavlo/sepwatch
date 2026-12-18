# LightGBM compact pour SepWatch

Ce profil facultatif répond aux critères de latence et d’erreur de SW-092 sur les journées synthétiques de SepWatch. Le profil de référence reste dans [models/gbm](../gbm/model_card.md).

## Résultats sur les journées 8 et 9

| Mesure | Résultat |
|---|---:|
| Erreur horizontale moyenne à 5 minutes, vitesse constante | 4 972 m |
| Erreur horizontale moyenne à 5 minutes, profil compact | 3 895 m |
| Réduction moyenne sur 32 477 observations | 21,7 % |
| Couverture des trois axes sur les dix horizons | 78,95 à 80,57 % |
| Fausses alertes par heure en mode nominal | 49,8 |
| Fausses alertes par heure au seuil de 0,5 | 20,0 |
| Préavis médian au seuil de 0,5 | 380 s |

Le détecteur retrouve les 59 conflits observés dans ce replay. Les rencontres injectées sont simples et le simulateur génère aussi les vols d’entraînement. Ces chiffres ne permettent aucune conclusion sur la sécurité en trafic réel.

[Rapport de replay](../../docs/compact/EVALUATION.md) · [Mesures de latence](../../docs/compact/latency.json) · [Importance des variables](gbm/meta.json)

## Entraînement et incertitude

Les jours 1 à 6 servent à l’entraînement. Le jour 7 sert au choix des paramètres, à l’arrêt anticipé et à la calibration. Les jours 8 et 9 servent à l’évaluation. Sept configurations ont été comparées à la main. Le profil retenu garde les dix horizons et les trois axes, avec 300 arbres au maximum par axe et un taux d’apprentissage de 0,18. Les six régressions quantiles utilisent au plus 70 arbres chacune, avec un taux de 0,15.

Les deux axes horizontaux utilisent une correction additive. À la verticale, de nombreux résidus nuls en palier créent des ex æquo avec une correction additive. Le calibrage prend donc le quantile à 80 % de l’erreur absolue par rapport au centre de la bande, divisée par sa demi-largeur avec un plancher d’un mètre. Les facteurs de chaque horizon sont dans [quantiles.json](gbm/quantiles.json). La couverture décrit les intervalles de position, sans garantir la calibration des probabilités de conflit.

## Mesure locale

Depuis `backend/`, lancer `uv run --extra ml sepwatch ml benchmark-compact`. Le test utilise 500 avions et trois séries de 20 cycles. Les trois premiers cycles de chaque série permettent la confirmation des pistes. La médiane des trois p50 de prédiction est de **25,7 ms** et celle des p95 de **27,9 ms**. Ces temps incluent les variables et les quantiles. Le suivi, la détection et la sérialisation sont mesurés séparément. La latence dépend de la machine et de la charge.

Pour entraîner un autre exemplaire, suivre le [pipeline ML](../../README.md#pipeline-ml). Pour lancer la démo locale avec ces poids, utiliser `SEPWATCH_MODEL_DIR=../models/compact uv run --extra ml sepwatch serve` depuis `backend/`.
