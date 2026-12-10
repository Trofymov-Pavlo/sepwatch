# ADR 003 — Calculs dans le plan suisse LV95

**Statut** : accepté

## Contexte
La détection a besoin de distances et de vitesses précises, calculées vite sur des tableaux numpy.

## Décision
Toutes les positions sont projetées en LV95 (EPSG:2056). Les caps OpenSky (nord vrai) sont corrigés de la convergence des méridiens.

## Alternative écartée
Haversine ou géodésiques sur WGS84.

## Conséquences
Le plan est métrique et exact à mieux que 0,1 % sur la zone, et la géométrie se fait en algèbre linéaire simple. Un test vérifie la correction de cap.
