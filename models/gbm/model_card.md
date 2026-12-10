# Model card — `gbm` (LightGBM, résidus de trajectoire)

## Ce que fait le modèle
Il prédit l'écart entre la position réelle d'un avion à `t+h` et l'extrapolation à vitesse constante de son état Kalman. L'écart est exprimé dans le repère de l'avion : le long de la route, en travers vers la droite, et à la verticale.
- **Trois régressions** (`ra`, `rc`, `rz`), l'horizon `h` étant une feature. Horizons d'entraînement : 15 s à 600 s.
- **Cible** : résidu / h, en m/s. La perte Huber le rend robuste aux mesures aberrantes.
- **Entre les horizons**, le prédicteur interpole linéairement les résidus (le résidu vaut 0 à h = 0).

## Données
- **Trafic synthétique** de `sepwatch simulate` : jours 1 à 6 en entraînement (1,1 M lignes), jour 7 en validation (early stopping), jours 8 et 9 en test.
- **Échantillonnage** : un point toutes les 30 s par piste confirmée. La cible est la position mesurée réellement, interpolée entre deux rapports distants de 30 s au plus.

## Features
Vitesse sol, taux vertical, altitude, taux de virage, variations de cap, de vitesse et de taux vertical sur 30/60/120 s, ancienneté de l'historique, position LV95, cap, distance et relèvement vers l'aéroport le plus proche, hauteur au-dessus de cet aéroport.

Les plus importantes, hors horizon, sont celles qui décrivent la phase de vol : vitesse, altitude, hauteur et distance par rapport à l'aéroport, taux vertical moyen.

## Performances (jours de test)
Voir [docs/EVALUATION.md](../../docs/EVALUATION.md). En résumé :
- −24 % de fausses alertes à rappel égal (100 %) ;
- −32 % d'erreur horizontale moyenne à 2 min, −70 % pendant les manœuvres.

## Limites
- **Entraîné sur le simulateur.** Il apprend en partie ses règles : vitesse limitée à 250 kt sous le FL100, mise en palier au niveau de croisière, virages aux points de route. **À ré-entraîner sur des données OpenSky réelles avant de tirer la moindre conclusion.**
- **Pas d'information de plan de vol** : il ne peut pas anticiper un virage décidé par le contrôleur.
- **Pas d'incertitude en sortie** (régression quantile prévue : SW-095).
- **Aucun usage opérationnel.**
