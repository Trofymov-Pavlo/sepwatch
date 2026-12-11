# Model card — `gbm` (LightGBM, résidus de trajectoire)

## Ce que fait le modèle
Il prédit l'écart entre la position réelle d'un avion à `t+h` et l'extrapolation à vitesse constante de son état Kalman. L'écart est exprimé dans le repère de l'avion : le long de la route, en travers vers la droite, et à la verticale.
- **Trois régressions** (`ra`, `rc`, `rz`), l'horizon `h` étant une feature. Horizons d'entraînement : 15 s à 600 s.
- **Cible** : résidu / h, en m/s. La perte Huber le rend robuste aux mesures aberrantes.
- **Entre les horizons**, le prédicteur interpole linéairement les résidus (le résidu vaut 0 à h = 0).

## Incertitude (SW-095)
- **Six modèles quantiles** (p10 et p90 pour chaque résidu), mêmes features, perte `quantile`, 400 arbres au plus.
- **Calibration conforme** : sur le jour de validation, on mesure de combien il faut élargir (ou resserrer) l'intervalle pour que 80 % des résidus réels tombent dedans, horizon par horizon. Cette marge est stockée dans `quantiles.json` et appliquée en ligne.
- **En ligne** : la largeur p10–p90 donne un écart-type par axe (largeur / 2,56). Il est calculé à 30, 60, 120, 300 et 600 s, puis interpolé. Il sert à la probabilité de conflit (SW-055) et au cône d'incertitude de l'écran (SW-079).
- **Couverture mesurée sur les jours de test** : 79 à 80 % le long de la route et en travers, à tous les horizons. Le vertical est à 92 % car les trois quarts des résidus verticaux sont exactement nuls (palier).
- **Hypothèse simplificatrice** : l'incertitude est traitée comme gaussienne et symétrique autour de la prédiction centrale, alors que les quantiles ne le sont pas toujours (une mise en palier ne se fait que dans un sens).

## Données
- **Trafic synthétique** de `sepwatch simulate` : jours 1 à 6 en entraînement (1,1 M lignes), jour 7 en validation (early stopping), jours 8 et 9 en test.
- **Échantillonnage** : un point toutes les 30 s par piste confirmée. La cible est la position mesurée réellement, interpolée entre deux rapports distants de 30 s au plus.

## Features
Vitesse sol, taux vertical, altitude, taux de virage, variations de cap, de vitesse et de taux vertical sur 30/60/120 s, ancienneté de l'historique, position LV95, cap, distance et relèvement vers l'aéroport le plus proche, hauteur au-dessus de cet aéroport.

Les plus importantes, hors horizon, sont celles qui décrivent la phase de vol : vitesse, altitude, hauteur et distance par rapport à l'aéroport, taux vertical moyen.

## Performances (jours de test)
Voir [docs/EVALUATION.md](../../docs/EVALUATION.md). En résumé :
- −24 % de fausses alertes à rappel égal (100 %) ;
- −32 % d'erreur horizontale moyenne à 2 min, −70 % pendant les manœuvres ;
- −70 % de fausses alertes en alertant sur P(conflit) ≥ 0,5, au prix d'un préavis plus court (380 s contre 490 s en médiane).
- Inférence : 24 ms pour 150 avions, 76 ms pour 500 (avec les quantiles), sur 8 cœurs.

## Limites
- **Entraîné sur le simulateur.** Il apprend en partie ses règles : vitesse limitée à 250 kt sous le FL100, mise en palier au niveau de croisière, virages aux points de route. **À ré-entraîner sur des données OpenSky réelles avant de tirer la moindre conclusion.**
- **Pas d'information de plan de vol** : il ne peut pas anticiper un virage décidé par le contrôleur.
- **Aucun usage opérationnel.**
