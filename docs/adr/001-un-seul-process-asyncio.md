# ADR 001 — Un seul process asyncio pour le temps réel

**Statut** : accepté

## Contexte
Le pipeline doit traiter au plus environ 500 avions toutes les 10 s, avec une latence inférieure à 1 s.

## Décision
Tout tourne dans un seul process Python asyncio : source, tracker, prédicteur, détecteur, alertes, API et WebSocket.

## Alternative écartée
Microservices reliés par Kafka ou Redis Streams.

## Conséquences
Simple à déboguer, à tester et à déployer. Un cycle mesuré fait 20 à 45 ms. Si la charge augmente, l'interface `TrafficSource` permet de découper plus tard.
