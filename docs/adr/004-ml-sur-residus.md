# ADR 004 — Le ML prédit un résidu par rapport à la vitesse constante

**Statut** : accepté

## Contexte
Il faut un modèle qui améliore une baseline solide, avec un gain mesurable et un retour sûr en cas de problème.

## Décision
Le modèle prédit l'écart à l'extrapolation linéaire, dans le repère de l'avion, divisé par l'horizon.

## Alternative écartée
Prédire directement la position absolue.

## Conséquences
Le problème est petit et indépendant de la direction de vol. Un modèle absent ou corrompu fait revenir automatiquement à CTRV.
