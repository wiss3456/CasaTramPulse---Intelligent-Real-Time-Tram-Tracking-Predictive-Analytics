# CasaTram AI — réseau de référence

> Réseau provisoire construit à partir des données Silver HTML et OSM. Aucun contrôle ou rapprochement de correspondances entre lignes n'est effectué ici.

## Résumé

- Lignes présentes : T1, T2, T3, T4.
- Stations de référence : 108.
- Relations OSM / directions : 8.
- Arrêts ordonnés des relations : 214.
- Liens HTML-OSM acceptés (règle automatique ou revue documentée) : 208.
- Segments entre points consécutifs des ways : 3522.
- Cas de réconciliation non résolus conservés : 12.

## Relations et directions OSM

| Ligne | Relations présentes |
|---|---:|
| T1 | 2 |
| T2 | 2 |
| T3 | 2 |
| T4 | 2 |

## Ruptures géographiques entre ways

Aucune rupture supérieure au seuil de contrôle de 100 m n'a été détectée.

## Interprétation géographique

- `route_segments.csv` contient les tronçons entre deux coordonnées consécutives à l'intérieur d'un way OSM; ce ne sont pas des segments métier entre stations.
- Les coordonnées exportées sont celles des points OSM; les ways ne sont pas raccordés artificiellement.
- `unresolved_reconciliation.csv` conserve séparément les liens qui ne satisfont pas les règles déterministes.
- Les noms HTML sont une référence secondaire; les liens automatiques HTML–OSM ne certifient pas l'identité terrain.
