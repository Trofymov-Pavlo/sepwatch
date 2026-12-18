# Évaluation

> Fichier généré par `sepwatch ml evaluate` : ne pas modifier à la main.

Jours de test : day8, day9.

## Niveau conflits (rejeu complet du pipeline)

Vérité terrain : pertes de séparation réellement observées entre les pistes (< 5 NM et < 800 ft, soit 1000 ft moins la tolérance).

| Prédicteur | Alertes | Précision | Rappel | Fausses alertes / h | Anticipation médiane |
|---|---|---|---|---|---|
| CV | 328 | 0.18 | 1.00 | 67.2 | 490 s |
| CTRV | 371 | 0.16 | 1.00 | 78.0 | 490 s |
| GBM | 260 | 0.23 | 1.00 | 49.8 | 500 s |
| GRU | 332 | 0.19 | 1.00 | 67.0 | 500 s |
| GBM P ≥ 0.3 | 306 | 0.20 | 1.00 | 61.5 | 480 s |
| GBM P ≥ 0.5 | 140 | 0.43 | 1.00 | 20.0 | 380 s |
| GBM P ≥ 0.7 | 104 | 0.57 | 1.00 | 11.2 | 310 s |
| GBM P ≥ 0.9 | 86 | 0.69 | 1.00 | 6.8 | 250 s |

**GBM vs CV : fausses alertes -26 %, rappel 1.00 contre 1.00.**

### Alerte sur la probabilité de conflit (SW-055)

Les lignes `GBM P>=x` alertent quand la probabilité de perte de séparation, estimée par Monte-Carlo (200 tirages par paire) à partir du couloir p10-p90 du modèle, dépasse le seuil x. Un seuil bas alerte plus tôt et plus souvent ; un seuil haut réduit les fausses alertes au risque d'en manquer.

| Seuil | Alertes | Précision | Rappel | Fausses alertes / h | vs CV | Anticipation médiane |
|---|---|---|---|---|---|---|
| 0.3 | 306 | 0.20 | 1.00 | 61.5 | -8 % | 480 s |
| 0.5 | 140 | 0.43 | 1.00 | 20.0 | -70 % | 380 s |
| 0.7 | 104 | 0.57 | 1.00 | 11.2 | -83 % | 310 s |
| 0.9 | 86 | 0.69 | 1.00 | 6.8 | -90 % | 250 s |

Le rappel reste à 100 % parce que les conflits injectés par le simulateur sont des trajectoires droites, donc certaines. Le vrai prix d'un seuil élevé est l'**anticipation** : l'alerte arrive quand l'incertitude s'est assez réduite, donc plus tard. Le choix du seuil est un compromis opérationnel entre fausses alertes et préavis, à faire avec des contrôleurs.

## Erreur de trajectoire horizontale (m)

| Horizon | CV moy. | CTRV moy. | GBM moy. | GBM vs CV | CV p95 | GBM p95 |
|---|---|---|---|---|---|---|
| 15 s | 45 | 49 | 34 | -25 % | 101 | 55 |
| 30 s | 96 | 116 | 65 | -32 % | 338 | 79 |
| 60 s | 272 | 359 | 180 | -34 % | 1488 | 229 |
| 90 s | 544 | 727 | 365 | -33 % | 3418 | 768 |
| 120 s | 911 | 1192 | 627 | -31 % | 5930 | 2566 |
| 180 s | 1906 | 2396 | 1373 | -28 % | 12231 | 9791 |
| 240 s | 3260 | 3961 | 2461 | -24 % | 20186 | 18757 |
| 300 s | 4972 | 5873 | 3895 | -22 % | 29390 | 28526 |
| 420 s | 9466 | 10728 | 7735 | -18 % | 49706 | 48827 |
| 600 s | 18222 | 19754 | 15510 | -15 % | 81209 | 79879 |

## Pendant les manœuvres (virage > 0,5 °/s ou |vz| > 2,5 m/s)

| Horizon | Échantillons | CV moy. | CTRV moy. | GBM moy. | GBM vs CV |
|---|---|---|---|---|---|
| 15 s | 11422 | 62 | 77 | 35 | -43 % |
| 30 s | 11203 | 146 | 219 | 62 | -58 % |
| 60 s | 10904 | 424 | 751 | 145 | -66 % |
| 90 s | 10596 | 836 | 1519 | 262 | -69 % |
| 120 s | 10281 | 1360 | 2405 | 414 | -70 % |
| 180 s | 9643 | 2658 | 4475 | 805 | -70 % |
| 240 s | 8995 | 4219 | 6827 | 1382 | -67 % |
| 300 s | 8344 | 6059 | 9433 | 2142 | -65 % |
| 420 s | 7036 | 10614 | 15449 | 3969 | -63 % |
| 600 s | 5124 | 18962 | 25167 | 7898 | -58 % |

## Erreur verticale moyenne (m)

| Horizon | CV | GBM |
|---|---|---|
| 15 s | 1 | 1 |
| 30 s | 3 | 2 |
| 60 s | 10 | 6 |
| 90 s | 20 | 11 |
| 120 s | 34 | 16 |
| 180 s | 74 | 31 |
| 240 s | 128 | 46 |
| 300 s | 196 | 65 |
| 420 s | 376 | 113 |
| 600 s | 769 | 197 |

## Calibration de l'incertitude (SW-095)

Part des positions réelles comprises dans l'intervalle p10-p90 prévu (objectif : 80 %). Quantiles LightGBM ajustés par une correction conforme calculée sur le jour de validation.

| Horizon | Le long de la route | En travers | Vertical |
|---|---|---|---|
| 15 s | 80% | 80% | 80% |
| 30 s | 81% | 80% | 80% |
| 60 s | 80% | 80% | 80% |
| 90 s | 80% | 79% | 80% |
| 120 s | 80% | 79% | 80% |
| 180 s | 80% | 79% | 80% |
| 240 s | 79% | 79% | 80% |
| 300 s | 80% | 80% | 81% |
| 420 s | 79% | 79% | 80% |
| 600 s | 80% | 80% | 80% |

La calibration verticale ajuste la demi-largeur par un facteur propre à chaque horizon. La demi-largeur avant correction vaut au moins un mètre.

## Analyse des erreurs (SW-099)

Pour chaque fausse alerte, on compare l'état des deux avions au moment de l'alerte et à l'heure du CPA prévu. La cause est la première qui s'applique : virage de plus de 15°, variation du taux vertical de plus de 2,5 m/s (mise en palier, début de descente), variation de vitesse de plus de 10 m/s, piste terminée avant le CPA (atterrissage ou sortie de zone), et sinon géométrie limite (la paire passe juste au-delà des minima).

| Cause | CV | GBM |
|---|---|---|
| changement vertical | 110 | 75 |
| virage | 93 | 60 |
| sortie de zone | 27 | 25 |
| changement de vitesse | 22 | 12 |
| géométrie limite | 8 | 17 |
| séparation verticale suffisante | 7 | 6 |
| atterrissage | 2 | 4 |
| **total** | 269 | 199 |

### Les 20 pires fausses alertes du GBM

Classées par niveau (STCA d'abord) puis par distance minimale prévue : ce sont les prédictions les plus sûres d'elles qui se sont trompées.

| Paire | Niveau | Distance prévue | CPA prévu dans | Distance réelle min. | Écart vertical | Cause |
|---|---|---|---|---|---|---|
| SWR719 / BAW2461 | STCA | 0.5 NM | 174 s | 8.0 NM | 559 ft | changement vertical |
| AUA533 / BAW3975 | STCA | 0.6 NM | 425 s | 14.2 NM | 0 ft | virage |
| EDW3521 / UAE4030 | STCA | 0.7 NM | 77 s | 0.6 NM | 6865 ft | séparation verticale suffisante |
| UAE1222 / UAE6892 | STCA | 0.8 NM | 522 s | 9.8 NM | 0 ft | virage |
| EDW3729 / BAW1752 | STCA | 1.0 NM | 545 s | 1.2 NM | 1397 ft | changement vertical |
| UAE2640 / UAE2942 | STCA | 1.0 NM | 207 s | 15.7 NM | 1048 ft | changement vertical |
| KLM1423 / UAE6892 | STCA | 1.0 NM | 37 s | 1.2 NM | 1140 ft | changement vertical |
| UAE1758 / SWR7505 | STCA | 1.3 NM | 191 s | 8.0 NM | 179 ft | virage |
| BAW9764 / AUA3718 | STCA | 1.3 NM | 151 s | 3.0 NM | 1043 ft | changement vertical |
| EZS3012 / KLM5802 | STCA | 1.4 NM | 335 s | 1.6 NM | 3024 ft | changement vertical |
| BAW1237 / AFR4532 | STCA | 1.4 NM | 416 s | 9.7 NM | 0 ft | sortie de zone |
| AFR6614 / UAE6716 | STCA | 1.4 NM | 193 s | 10.9 NM | 4365 ft | changement vertical |
| BAW9216 / UAE3368 | STCA | 1.4 NM | 199 s | 11.2 NM | 2046 ft | changement vertical |
| KLM1629 / SWR5225 | STCA | 1.6 NM | 230 s | 9.5 NM | 388 ft | changement vertical |
| KLM948 / RYR3607 | STCA | 2.0 NM | 24 s | 2.1 NM | 2928 ft | séparation verticale suffisante |
| KLM6594 / AFR4957 | STCA | 2.1 NM | 13 s | 2.2 NM | 2761 ft | atterrissage |
| BAW9216 / EDW2674 | STCA | 2.2 NM | 215 s | 2.1 NM | 1394 ft | changement vertical |
| AFR9456 / EDW2691 | STCA | 2.2 NM | 387 s | 13.9 NM | 0 ft | sortie de zone |
| BAW2580 / KLM9325 | STCA | 2.2 NM | 372 s | 7.3 NM | 991 ft | virage |
| RYR3548 / SWR910 | STCA | 2.4 NM | 331 s | 19.4 NM | 0 ft | virage |

### Conflits manqués

Aucun conflit manqué sur les jours de test.

**Lecture.** La plupart des fausses alertes viennent de manœuvres que rien ne laissait prévoir au moment de l'alerte : un virage à un point de route, une mise en palier avant le niveau de l'autre avion. Le GBM en élimine une partie, celles qu'annoncent la phase de vol et la position (approche, montée initiale). Les autres demandent une information que l'ADS-B ne donne pas : la route du plan de vol et le niveau autorisé (sélectionné au pilote automatique, disponible en Mode S EHS mais pas dans OpenSky `/states`).

## Limites

- Ces chiffres viennent du **trafic synthétique** (`sepwatch simulate`) : ils valident la méthode et le code, pas la performance sur du trafic réel. Le modèle apprend en partie la dynamique du simulateur (montées, mises en palier, virages aux points de route).
- Les vrais résultats viendront des données OpenSky enregistrées (`sepwatch record`), avec exactement les mêmes commandes.
- CTRV fait plus de fausses alertes que CV : prolonger un virage en cours se trompe souvent, car les virages du simulateur (et du réel) s'arrêtent à un cap précis.
