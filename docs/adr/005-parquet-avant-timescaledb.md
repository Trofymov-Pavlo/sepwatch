# ADR 005 — Parquet d'abord, TimescaleDB ensuite

**Statut** : accepté

## Contexte
Il faut stocker les données brutes pour le replay et le ML, et l'historique des alertes.

## Décision
Pour l'instant : fichiers Parquet partitionnés par date et heure, historique des alertes en mémoire.

## Alternative écartée
TimescaleDB dès le départ, comme prévu dans le plan.

## Conséquences
Moins de pièces mobiles pour la démo. TimescaleDB (SW-061) viendra quand une requête ou une rétention l'exigera.
