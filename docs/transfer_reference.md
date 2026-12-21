# Référence des correspondances

`data/silver/reference/reference_transfers.csv` est la seule source qui autorise le générateur Gold à créer une correspondance entre deux lignes.

Chaque ligne décrit une paire de stations distinctes, avec les champs suivants :

- `line_id_a`, `station_name_a` : ligne et nom exact de la première station dans `reference_line_stops.csv`.
- `line_id_b`, `station_name_b` : ligne et nom exact de la deuxième station.
- `source_name`, `source_url`, `source_page_or_section` : provenance consultable (par exemple le plan officiel et sa page/zone).
- `evidence_note` : élément précis qui justifie la paire.
- `validation_status` : `documented` si la source présente explicitement la correspondance, sinon `pending_source_review`.

Ne pas déduire une correspondance à partir d'un nom identique, d'une proximité géographique ou d'un croisement visuel approximatif. Le plan est schématique. Les coordonnées OSM restent utiles pour contrôler la cohérence géographique; la distance est enregistrée dans `station_connections.csv` à titre descriptif et n'ajoute jamais une paire.

Le fichier démarre sans correspondance préremplie, car les sources Silver présentes ne contiennent pas encore de transcription vérifiée des symboles de correspondance du plan. Cela évite d'enregistrer comme faits les anciens candidats produits par le seuil de distance. Ajouter uniquement les paires appuyées par une source documentaire explicite; conserver les noms de stations propres à chaque ligne, même lorsque leurs noms diffèrent.

Après avoir renseigné cette référence, relancer `src/gold/build_reference_network.py`. Le script vérifiera que les deux stations existent dans la référence HTML, puis écrira uniquement ces paires dans `data/gold/network/station_connections.csv`. Il ne crée plus `potential_transfers.csv` ni `transfer_candidates_osm.csv`.
