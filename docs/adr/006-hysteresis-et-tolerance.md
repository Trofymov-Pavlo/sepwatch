# ADR 006 — Hystérésis des alertes et tolérance verticale

**Statut** : accepté

## Contexte
Des alertes qui clignotent, ou qui se déclenchent à chaque croisement légal à 1000 ft, rendraient l'outil inutilisable.

## Décision
Une alerte est confirmée après 2 cycles et résolue après 3. Le seuil vertical effectif est de 800 ft (1000 ft moins une tolérance de 200 ft).

## Alternative écartée
Afficher les alertes brutes de chaque cycle, avec un seuil strict à 1000 ft.

## Conséquences
Les fausses alertes passent de plusieurs centaines à quelques dizaines par heure sur le trafic synthétique. C'est le même compromis que les systèmes STCA opérationnels.
