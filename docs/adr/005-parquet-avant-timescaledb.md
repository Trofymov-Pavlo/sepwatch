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

## Complément du 18 décembre 2026

Le besoin de conserver le cycle de vie des alertes après un redémarrage motive une archive SQL optionnelle (SW-061 et SW-062). Le fichier `compose.db.yml` active cette archive pour le serveur. La collecte Parquet et son export quotidien restent autonomes. La démo publique ne dépend pas de PostgreSQL.

Le service d’écriture abandonne les cycles qu’il ne peut pas conserver et expose les pertes dans `/api/stats`. La base constitue donc un historique de travail, sans garantie d’exhaustivité. Le replay et les exports ML continuent à lire les fichiers Parquet.
