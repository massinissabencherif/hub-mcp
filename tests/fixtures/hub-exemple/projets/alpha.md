# Projet — Alpha, collecte automatisée (phase 1)

## Objectif

Collecter chaque nuit des sources publiques et produire un rapport.

## Architecture

```
sources → collecteurs → base → rapport
```

## Étapes

1. [x] Collecte des sources + rapport OK / KO
2. [x] Stockage, dédoublonnage, JSON du jour
3. [ ] Tri et résumé par l'IA
4. [ ] Déploiement sur le serveur
5. [ ] Page web

**Terminé quand** : rapport en ligne chaque matin, 7 jours d'affilée.

## Statut

Étapes 1 et 2 terminées le 2026-12-09.

## Prochaine étape

Étape 3 : tri et résumé par l'IA.

## Blocages

Aucun. Défauts relevés :
- ~~Source tronquée~~ → corrigé le 2026-12-09.
- ~~Source morte~~ → désactivée le 2026-12-09.
- **Classements sans date** → filtrer avant l'IA.
- **Angles morts** : sujets manquants.

## Journal

- 2026-11-25 : cartographie des sources.
- 2026-12-09 : étapes 1 et 2 terminées.
