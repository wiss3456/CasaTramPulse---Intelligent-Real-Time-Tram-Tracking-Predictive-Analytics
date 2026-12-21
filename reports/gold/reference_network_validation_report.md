# Validation du réseau de référence CasaTram AI

Ce rapport contrôle la structure des itinéraires pour préparer la simulation GPS. Il n'analyse pas les correspondances entre lignes.

## Résumé

- Lignes : 4 ; stations de référence : 108.
- Relations/directions : 8 ; arrêts directionnels : 214.
- Objets OSM associés : 208 ; segments de ways : 3522.
- Cas de réconciliation non résolus : 12 (conservés séparément).
- État de préparation : à examiner; une préparation structurelle ne certifie pas les temps de trajet.
- Anomalies : Critical=0, High=0, , Low=0.

## Contrôles

| Catégorie | Contrôle | Résultat | Détail |
|---|---|---|---|
| lines | T1–T4 présentes | OK | présentes=['T1', 'T2', 'T3', 'T4'] |
| stations | Occurrences HTML conservées | OK | Gold=108, Silver=108 |
| sequences | Séquences de référence HTML continues | OK | lignes en anomalie=0 |
| directions | Deux directions OSM T1 | OK | relations=2; directions=['forward', 'reverse'] |
| directions | Deux directions OSM T2 | OK | relations=2; directions=['forward', 'reverse'] |
| directions | Deux directions OSM T3 | OK | relations=2; directions=['forward', 'reverse'] |
| directions | Deux directions OSM T4 | OK | relations=2; directions=['forward', 'reverse'] |
| directions | Relations OSM Silver exportées | OK | Silver=8, Gold=8 |
| associations | Associations OSM justified by automatic decisions or reviewed overlay | OK | Gold links=208; unsupported=0 |
| geometry | Points source Silver préservés | OK | extrémités différentes ou absentes=0 |
| geometry | Géométries présentes | OK | segments=3522 |
| continuity | Ruptures > 100 m | OK | ruptures=0 |
| geometry | Export GeoJSON cohérent avec route_segments.csv | OK | CSV=3522; GeoJSON=3522 |
| coordinates | Coordonnées présentes valides et cohérentes | OK | écarts ou valeurs invalides=0 |
| terminus | Origine et terminus comparés aux arrêts extrêmes | OK | différences de libellé à revoir=0 |
| provenance | Provenance HTML présente | OK | stations sans provenance=0 |
| sequences | Séquences d'arrêts OSM continues | OK | relations en anomalie=0 |

## Ruptures géographiques détectées

Aucune rupture supérieure au seuil de 100 m détectée.

## Anomalies à examiner

- **Medium / station_osm_link_missing** (T1, Technopark, T1-S006): Aucun lien OSM déterministe ni coordonnée OSM n'est disponible pour cette occurrence de station. Valeur : ``.
- **Medium / station_osm_link_missing** (T3, Idriss El Allam, T3-S017): Aucun lien OSM déterministe ni coordonnée OSM n'est disponible pour cette occurrence de station. Valeur : ``.
- **Medium / station_osm_link_missing** (T4, Idriss El Harti, T4-S013): Aucun lien OSM déterministe ni coordonnée OSM n'est disponible pour cette occurrence de station. Valeur : ``.
- **Medium / station_osm_link_missing** (T4, Zone Industrielle, T4-S018): Aucun lien OSM déterministe ni coordonnée OSM n'est disponible pour cette occurrence de station. Valeur : ``.

## Limites et interprétation

Les segments représentent des paires de coordonnées consécutives à l'intérieur d'un way OSM. Ils ne représentent pas les segments métier entre stations. Les coordonnées et identifiants OSM sont conservés sans correction automatique. Une continuité géométrique acceptable ne certifie pas le service réel. Une rupture est documentée, jamais comblée artificiellement.

Le contrôle confirme une préparation structurelle, pas la précision opérationnelle d'une simulation. Les relations OSM et les rapprochements HTML restent dépendants de leurs sources et décisions Silver.
