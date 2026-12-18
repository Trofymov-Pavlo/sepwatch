# Évaluation

> Fichier généré par `sepwatch ml evaluate` : ne pas modifier à la main.

Jours de test : day8, day9.

## Niveau conflits (rejeu complet du pipeline)

Vérité terrain : pertes de séparation réellement observées entre les pistes (< 5 NM et < 800 ft, soit 1000 ft moins la tolérance).

| Prédicteur | Alertes | Précision | Rappel | Fausses alertes / h | Anticipation médiane |
|---|---|---|---|---|---|
| CV | 328 | 0.18 | 1.00 | 67.2 | 490 s |
| CTRV | 371 | 0.16 | 1.00 | 78.0 | 490 s |
| GBM | 268 | 0.23 | 1.00 | 51.2 | 510 s |
| GRU | 332 | 0.19 | 1.00 | 67.0 | 500 s |
| GBM P ≥ 0.3 | 321 | 0.18 | 1.00 | 65.5 | 480 s |
| GBM P ≥ 0.5 | 141 | 0.43 | 1.00 | 20.0 | 380 s |
| GBM P ≥ 0.7 | 98 | 0.60 | 1.00 | 9.8 | 300 s |
| GBM P ≥ 0.9 | 85 | 0.71 | 1.00 | 6.2 | 250 s |

**GBM vs CV : fausses alertes -24 %, rappel 1.00 contre 1.00.**

### Alerte sur la probabilité de conflit (SW-055)

Les lignes `GBM P>=x` alertent quand la probabilité de perte de séparation, estimée par Monte-Carlo (200 tirages par paire) à partir du couloir p10-p90 du modèle, dépasse le seuil x. Un seuil bas alerte plus tôt et plus souvent ; un seuil haut réduit les fausses alertes au risque d'en manquer.

| Seuil | Alertes | Précision | Rappel | Fausses alertes / h | vs CV | Anticipation médiane |
|---|---|---|---|---|---|---|
| 0.3 | 321 | 0.18 | 1.00 | 65.5 | -3 % | 480 s |
| 0.5 | 141 | 0.43 | 1.00 | 20.0 | -70 % | 380 s |
| 0.7 | 98 | 0.60 | 1.00 | 9.8 | -85 % | 300 s |
| 0.9 | 85 | 0.71 | 1.00 | 6.2 | -91 % | 250 s |

Le rappel reste à 100 % parce que les conflits injectés par le simulateur sont des trajectoires droites, donc certaines. Le vrai prix d'un seuil élevé est l'**anticipation** : l'alerte arrive quand l'incertitude s'est assez réduite, donc plus tard. Le choix du seuil est un compromis opérationnel entre fausses alertes et préavis, à faire avec des contrôleurs.

## Erreur de trajectoire horizontale (m)

| Horizon | CV moy. | CTRV moy. | GBM moy. | GBM vs CV | CV p95 | GBM p95 |
|---|---|---|---|---|---|---|
| 15 s | 45 | 49 | 34 | -26 % | 101 | 54 |
| 30 s | 96 | 116 | 65 | -33 % | 338 | 78 |
| 60 s | 272 | 359 | 179 | -34 % | 1488 | 222 |
| 90 s | 544 | 727 | 363 | -33 % | 3418 | 744 |
| 120 s | 911 | 1192 | 623 | -32 % | 5930 | 2630 |
| 180 s | 1906 | 2396 | 1371 | -28 % | 12231 | 9804 |
| 240 s | 3260 | 3961 | 2458 | -25 % | 20186 | 18769 |
| 300 s | 4972 | 5873 | 3898 | -22 % | 29390 | 28432 |
| 420 s | 9466 | 10728 | 7763 | -18 % | 49706 | 48864 |
| 600 s | 18222 | 19754 | 15628 | -14 % | 81209 | 80299 |

### GRU et LightGBM sur les mêmes pistes

Le GRU utilise cinq observations espacées de 30 s. Pour les pistes récentes, la première observation est répétée à gauche. Le modèle apprend sur les jours 1 à 6 et la validation du jour 7 sélectionne les poids. Le tableau compare les erreurs horizontales moyennes sur les jours synthétiques 8 et 9.

| Horizon | N | LightGBM (m) | GRU (m) | GRU vs GBM |
|---|---:|---:|---:|---:|
| 15 s | 44261 | 34 | 35 | +4.33% |
| 30 s | 43359 | 65 | 68 | +5.59% |
| 60 s | 42114 | 179 | 188 | +4.96% |
| 90 s | 40877 | 363 | 377 | +4.01% |
| 120 s | 39646 | 623 | 644 | +3.29% |
| 180 s | 37213 | 1371 | 1395 | +1.77% |
| 240 s | 34818 | 2458 | 2474 | +0.64% |
| 300 s | 32477 | 3898 | 3900 | +0.07% |
| 420 s | 27972 | 7763 | 7748 | -0.20% |
| 600 s | 21535 | 15628 | 15585 | -0.27% |

Le tableau des conflits donne aussi le rappel et le préavis du GRU en replay.

[TorchScript · 11550 paramètres](../backend/train_gru.py) · [JSON](gru.json)

### Où la vitesse constante échoue-t-elle ?

Le [notebook](../backend/exploration.ipynb) reproduit les journées synthétiques day8 et day9. Chaque piste confirmée est échantillonnée toutes les 30 s. La phase est déterminée au départ de la prédiction, sans lissage.

![Répartition des prédictions par phase de vol](cv/phases.png)

À deux minutes, l'erreur horizontale moyenne atteint 2 032 m en montée contre 770 m en croisière. Seules les prédictions dont la cible est encore observable sont retenues. À cet horizon, le palier bas ne compte que 79 échantillons sur 39 646.

![Erreurs horizontale et verticale par phase et par horizon](cv/errors.png)

Deux cas extrêmes illustrent l'effet d'un changement de vitesse. Après le virage, l'avion se trouve à 25 km à droite de la route prévue. Lors de la mise en palier, la projection prolonge la montée et surestime l'altitude de 1 458 m à deux minutes.

![Virage et mise en palier sur deux vols simulés](cv/examples.png)

## Pendant les manœuvres (virage > 0,5 °/s ou |vz| > 2,5 m/s)

| Horizon | Échantillons | CV moy. | CTRV moy. | GBM moy. | GBM vs CV |
|---|---|---|---|---|---|
| 15 s | 11422 | 62 | 77 | 35 | -44 % |
| 30 s | 11203 | 146 | 219 | 61 | -58 % |
| 60 s | 10904 | 424 | 751 | 143 | -66 % |
| 90 s | 10596 | 836 | 1519 | 255 | -70 % |
| 120 s | 10281 | 1360 | 2405 | 403 | -70 % |
| 180 s | 9643 | 2658 | 4475 | 800 | -70 % |
| 240 s | 8995 | 4219 | 6827 | 1377 | -67 % |
| 300 s | 8344 | 6059 | 9433 | 2155 | -64 % |
| 420 s | 7036 | 10614 | 15449 | 4095 | -61 % |
| 600 s | 5124 | 18962 | 25167 | 8319 | -56 % |

## Erreur verticale moyenne (m)

| Horizon | CV | GBM |
|---|---|---|
| 15 s | 1 | 1 |
| 30 s | 3 | 2 |
| 60 s | 10 | 6 |
| 90 s | 20 | 11 |
| 120 s | 34 | 16 |
| 180 s | 74 | 29 |
| 240 s | 128 | 43 |
| 300 s | 196 | 60 |
| 420 s | 376 | 109 |
| 600 s | 769 | 180 |

## Calibration de l'incertitude (SW-095)

Part des positions réelles comprises dans l'intervalle p10-p90 prévu (objectif : 80 %). Quantiles LightGBM ajustés par une correction conforme calculée sur le jour de validation.

| Horizon | Le long de la route | En travers | Vertical |
|---|---|---|---|
| 15 s | 80% | 80% | 93% |
| 30 s | 80% | 80% | 93% |
| 60 s | 80% | 79% | 93% |
| 90 s | 80% | 79% | 92% |
| 120 s | 79% | 79% | 92% |
| 180 s | 80% | 79% | 92% |
| 240 s | 80% | 79% | 92% |
| 300 s | 79% | 79% | 92% |
| 420 s | 80% | 79% | 93% |
| 600 s | 80% | 79% | 93% |

La couverture verticale dépasse 85 % à tous les horizons. Les nombreux résidus nuls en palier limitent la précision de la correction additive.

## Analyse des erreurs (SW-099)

Pour chaque fausse alerte, on compare l'état des deux avions au moment de l'alerte et à l'heure du CPA prévu. La cause est la première qui s'applique : virage de plus de 15°, variation du taux vertical de plus de 2,5 m/s (mise en palier, début de descente), variation de vitesse de plus de 10 m/s, piste terminée avant le CPA (atterrissage ou sortie de zone), et sinon géométrie limite (la paire passe juste au-delà des minima).

| Cause | CV | GBM |
|---|---|---|
| changement vertical | 110 | 65 |
| virage | 93 | 69 |
| sortie de zone | 27 | 28 |
| changement de vitesse | 22 | 12 |
| géométrie limite | 8 | 20 |
| séparation verticale suffisante | 7 | 8 |
| atterrissage | 2 | 3 |
| **total** | 269 | 205 |

### Les 20 pires fausses alertes du GBM

Classées par niveau (STCA d'abord) puis par distance minimale prévue : ce sont les prédictions les plus sûres d'elles qui se sont trompées.

| Paire | Niveau | Distance prévue | CPA prévu dans | Distance réelle min. | Écart vertical | Cause |
|---|---|---|---|---|---|---|
| EDW3521 / UAE4030 | STCA | 0.5 NM | 211 s | 0.6 NM | 6865 ft | séparation verticale suffisante |
| AUA533 / BAW3975 | STCA | 0.6 NM | 425 s | 14.2 NM | 0 ft | virage |
| EDW3729 / BAW1752 | STCA | 0.7 NM | 543 s | 1.2 NM | 1397 ft | changement vertical |
| UAE1222 / UAE6892 | STCA | 1.0 NM | 522 s | 9.8 NM | 0 ft | virage |
| KLM1423 / UAE6892 | STCA | 1.0 NM | 37 s | 1.2 NM | 1140 ft | changement vertical |
| UAE1758 / SWR7505 | STCA | 1.3 NM | 191 s | 8.0 NM | 179 ft | virage |
| BAW9764 / AUA3718 | STCA | 1.3 NM | 182 s | 3.0 NM | 1043 ft | changement vertical |
| EZS3012 / KLM5802 | STCA | 1.3 NM | 349 s | 1.6 NM | 3024 ft | changement vertical |
| AFR6614 / UAE6716 | STCA | 1.4 NM | 193 s | 10.9 NM | 4365 ft | changement vertical |
| BAW9216 / UAE3368 | STCA | 1.4 NM | 169 s | 11.2 NM | 2046 ft | changement vertical |
| BAW1237 / AFR4532 | STCA | 1.5 NM | 416 s | 9.7 NM | 0 ft | sortie de zone |
| KLM1629 / SWR5225 | STCA | 1.8 NM | 302 s | 9.5 NM | 388 ft | changement vertical |
| KLM948 / RYR3607 | STCA | 2.0 NM | 24 s | 2.1 NM | 2928 ft | séparation verticale suffisante |
| KLM6594 / AFR4957 | STCA | 2.1 NM | 12 s | 2.2 NM | 2761 ft | atterrissage |
| AFR9456 / EDW2691 | STCA | 2.2 NM | 387 s | 13.9 NM | 0 ft | sortie de zone |
| BAW2580 / KLM9325 | STCA | 2.3 NM | 371 s | 7.3 NM | 991 ft | virage |
| BAW9216 / EDW2674 | STCA | 2.3 NM | 411 s | 2.1 NM | 1394 ft | séparation verticale suffisante |
| RYR3548 / SWR910 | STCA | 2.4 NM | 331 s | 19.4 NM | 0 ft | virage |
| BAW7859 / EZS8901 | STCA | 2.6 NM | 497 s | 10.6 NM | 0 ft | virage |
| THY9691 / AFR9529 | STCA | 3.0 NM | 62 s | 3.1 NM | 1326 ft | changement vertical |

### Conflits manqués

Aucun conflit manqué sur les jours de test.

**Lecture.** La plupart des fausses alertes viennent de manœuvres que rien ne laissait prévoir au moment de l'alerte : un virage à un point de route, une mise en palier avant le niveau de l'autre avion. Le GBM en élimine une partie, celles qu'annoncent la phase de vol et la position (approche, montée initiale). Les autres demandent une information que l'ADS-B ne donne pas : la route du plan de vol et le niveau autorisé (sélectionné au pilote automatique, disponible en Mode S EHS mais pas dans OpenSky `/states`).

## Test de charge (SW-082)

`sepwatch bench` : ciel synthétique (caps aléatoires, niveaux semi-circulaires, 30 % d'avions en évolution, sans déconfliction), un cycle toutes les 10 s simulées. Durées en millisecondes sur la machine de développement (Apple Silicon, 8 cœurs). Le trafic réel dans la zone est de l'ordre de 150 avions à la pointe.

| Avions | Prédicteur | Alertes | Suivi | Prédiction | Détection | Cycle p50 | Cycle p95 |
|---|---|---|---|---|---|---|---|
| 150 | CV | 25 | 4 | 0 | 3 | 10 | 10 |
| 150 | GBM | 29 | 5 | 24 | 7 | 40 | 40 |
| 150 | GBM P ≥ 0.5 | 16 | 5 | 24 | 72 | 108 | 118 |
| 500 | CV | 149 | 15 | 1 | 17 | 42 | 50 |
| 500 | GBM | 251 | 15 | 76 | 56 | 162 | 175 |
| 500 | GBM P ≥ 0.5 | 132 | 15 | 69 | 765 | 863 | 907 |
| 1500 | CV | 1435 | 44 | 3 | 130 | 217 | 231 |
| 1500 | GBM | 2311 | 45 | 193 | 473 | 776 | 813 |
| 1500 | GBM P ≥ 0.5 | 1244 | 44 | 193 | 6514 | 6803 | 7446 |

Avec une trajectoire nominale (CV ou GBM), le cycle reste sous la seconde jusqu'à 1500 avions. Le mode probabiliste coûte surtout en détection : le Monte-Carlo est fait sur chaque paire qui peut atteindre le seuil, et leur nombre croît comme le carré de la densité. Il tient largement dans le cycle de 10 s au trafic réel (environ 0,1 s), mais pas à 1500 avions ; il faudrait alors une approximation gaussienne analytique au lieu des tirages, ou ne recalculer la probabilité que pour les paires qui changent.

## Limites

- Ces chiffres viennent du **trafic synthétique** (`sepwatch simulate`) : ils valident la méthode et le code, pas la performance sur du trafic réel. Le modèle apprend en partie la dynamique du simulateur (montées, mises en palier, virages aux points de route).
- Les vrais résultats viendront des données OpenSky enregistrées (`sepwatch record`), avec exactement les mêmes commandes.
- CTRV fait plus de fausses alertes que CV : prolonger un virage en cours se trompe souvent, car les virages du simulateur (et du réel) s'arrêtent à un cap précis.
