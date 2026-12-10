# ADR 002 — Le même pipeline pour le live et le replay

**Statut** : accepté

## Contexte
On veut faire une démo à toute heure, évaluer le ML dans les conditions réelles et avoir des tests de bout en bout déterministes.

## Décision
`OpenSkySource` et `ReplaySource` implémentent le même Protocol `TrafficSource`. Le replay simule le temps (vitesse ×1 à ×60, ou 0 = aussi vite que possible).

## Alternative écartée
Des scripts d'évaluation séparés du pipeline.

## Conséquences
L'évaluation (`ml evaluate`) rejoue exactement le code de production. Le test E2E de la CI vérifie la détection des conflits injectés.
