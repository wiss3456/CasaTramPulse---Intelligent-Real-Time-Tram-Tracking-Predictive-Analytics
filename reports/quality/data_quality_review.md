# Revue des constats de qualité CasaTram AI

## Périmètre et méthode

Cette revue porte sur les rapports et fichiers Silver existants. Les scripts de validation n'ont pas été relancés et les données CSV/Parquet n'ont pas été modifiées. Les décisions ci-dessous sont des annotations de revue, pas des corrections appliquées aux sources.

## Référence HTML

| Constat existant | Classification | Décision et justification |
|---|---|---|
| `HTMLQ-0001` — toutes les lignes en `pending_manual_review` | Information incertaine / statut attendu | Conserver le statut. La page est une source secondaire ; ce statut ne signifie pas que l'extraction a échoué. |
| `HTMLQ-0002` — Gare de l'Oasis | Particularité légitime de slug | Le snapshot contient le lien `gare-de-loasis`. L'apostrophe est omise dans le slug du site ; ce n'est pas une erreur d'extraction. |
| `HTMLQ-0003` — Cité de l'Air | Particularité légitime de slug | Le slug `cite-de-lair` omet l'apostrophe. Le nom et l'URL observés restent inchangés. |
| `HTMLQ-0004` — L'Hermitage | Particularité légitime de slug | Le slug `lhermitage` omet l'apostrophe. Pas de correction des données. |
| `HTMLQ-0005` — Préfecture d'Aïn Sebaâ | Particularité légitime de slug | Le slug `prefecture-dain-sebaa` omet l'apostrophe. Pas de correction des données. |
| `HTMLQ-0006` — Gare d'Aïn Sebaâ | Particularité légitime de slug | Le slug `gare-dain-sebaa` omet l'apostrophe. Pas de correction des données. |
| `HTMLQ-0007` et `HTMLQ-0009` — Idriss | Lien réutilisé confirmé / stations distinctes | Conserver Idriss El Allam sur T3 et Idriss El Harti sur T4 comme deux stations distinctes. Ne pas fusionner, renommer ni réaffecter. |
| `HTMLQ-0008` — Faculté Ben M'Sick | Particularité légitime de slug | Le slug `faculte-ben-msick` omet l'apostrophe. Pas de correction des données. |

Les six alertes de slug viennent de la règle de translittération du validateur, qui transformait chaque apostrophe en tiret. `validate_html_quality.py` a été ajusté pour suivre la convention de slug observée (apostrophe omise). Le scraper et les CSV restent inchangés. Le rapport HTML existant reste à régénérer lors d'une prochaine exécution autorisée ; il n'a pas été régénéré ici.

## Données OSM

### Noms présents sur plusieurs objets

L'examen en lecture seule des 105 constats donne :

- **104 groupes** contiennent deux objets d'arrêt du même nom, présents dans deux relations OSM différentes de la même ligne, avec des coordonnées distantes de moins de 100 m. Les relations sont les deux sens de circulation. Parmi ces groupes, 34 sont étiquetés `platform` et 70 `stop_position`.
- Ces objets sont des représentations directionnelles distinctes. Ils sont conservés ; aucune déduplication ou fusion n'est justifiée.
- **Attacharouk** est le cas restant : quatre identifiants répartis entre quatre relations, avec une séparation maximale d'environ 368 m. Il demeure ambigu et nécessite une revue spécifique avant toute décision.

### Distances T2

Les deux alertes correspondent aux mêmes arrêts voisins dans les deux relations de sens opposés :

- relation `8275661` : Dar Lamane, séquence 26, puis Al Wifaq, séquence 27 ; distance 1 829,17 m ;
- relation `9518676` : Al Wifaq, séquence 5, puis Dar Lamane, séquence 6 ; distance 1 827,74 m.

La référence HTML T2 place également Dar Lamane et Al Wifaq consécutivement (séquences 27 et 28, numérotation commençant à 1). Les deux directions OSM concordent donc sur l'ordre inversé et la longue distance. À ce stade, c'est une **longue interstation cohérente dans les deux sources disponibles**, pas une preuve d'arrêt manquant. Conserver l'alerte comme particularité documentée ; ne pas insérer une station fictive.

### Géométries et distance de 0 m

L'inspection statique de `src/silver/extract_osm.py` confirme que les points de géométrie sont extraits des membres OSM de type `way` et portent `osm_way_id` et `point_sequence`. `validate_osm_quality.py` reconstruit ensuite les ways, les projette en EPSG:32629 et calcule l'union des ways par relation avant de mesurer les arrêts. La géométrie de contrôle est donc construite depuis les ways, pas depuis les coordonnées d'arrêt.

Le résultat de 0 m pour les 214 arrêts peut s'expliquer par des points d'arrêt placés sur les ways OSM. Il ne permet pas à lui seul de certifier la topologie ou la qualité du tracé. Aucun ajustement automatique n'est fait.

### Provenance Bronze vers Silver

Le manifeste OSM utilise `bronze_path` et `source_path`, alors que le validateur cherchait seulement des clés génériques telles que `path` ou `filename`. Le rapport d'extraction Silver indique déjà `data/bronze/osm/osm_casablanca_tram.json` comme fichier source.

`validate_osm_quality.py` a été modifié pour reconnaître ces clés de manifeste, comparer le SHA256 au fichier Bronze candidat et contrôler que le `source_file` du rapport d'extraction Silver désigne bien un fichier OSM Bronze trouvé. **Ces nouveaux contrôles n'ont pas été exécutés** : aucune conclusion sur la correspondance effective des empreintes n'est tirée dans cette revue.

## Suite nécessaire

1. Examiner spécifiquement les quatre objets OSM Attacharouk avant toute déduplication.
2. Lors de la prochaine exécution autorisée, relancer les validateurs HTML et OSM pour actualiser les rapports et vérifier les contrôles d'apostrophes et de provenance ajoutés.
3. Conserver les CSV/Parquet Silver et les données Bronze tels quels jusqu'à une décision documentée.

Cette revue vérifie la cohérence entre les fichiers présents ; elle ne certifie pas l'exactitude officielle du réseau. La référence HTML est secondaire et OSM est une base cartographique contributive.
