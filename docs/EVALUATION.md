# Évaluation

> Fichier généré par `sepwatch ml evaluate` : ne pas modifier à la main.

Jours de test : day8, day9.

## Niveau conflits (rejeu complet du pipeline)

Vérité terrain : pertes de séparation réellement observées entre les pistes (< 5 NM et < 800 ft, soit 1000 ft moins la tolérance).

| Prédicteur | Alertes | Précision | Rappel | Fausses alertes / h | Anticipation médiane |
|---|---|---|---|---|---|
| CV | 328 | 0.18 | 1.00 | 67.2 | 500 s |
| CTRV | 371 | 0.16 | 1.00 | 78.0 | 500 s |
| GBM | 268 | 0.23 | 1.00 | 51.2 | 502 s |

**GBM vs CV : fausses alertes -24 %, rappel 1.00 contre 1.00.**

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

## Limites

- Ces chiffres viennent du **trafic synthétique** (`sepwatch simulate`) : ils valident la méthode et le code, pas la performance sur du trafic réel. Le modèle apprend en partie la dynamique du simulateur (montées, mises en palier, virages aux points de route).
- Les vrais résultats viendront des données OpenSky enregistrées (`sepwatch record`), avec exactement les mêmes commandes.
- CTRV fait plus de fausses alertes que CV : prolonger un virage en cours se trompe souvent, car les virages du simulateur (et du réel) s'arrêtent à un cap précis.
