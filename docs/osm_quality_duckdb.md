# Contrôle qualité OSM avec DuckDB

Le script `src/silver/validate_osm_quality.py` charge les quatre Parquet Silver sans les modifier, exécute des contrôles relationnels en SQL DuckDB et conserve les résultats dans `data/quality/osm_quality.duckdb`.

## Tables persistantes

| Table | Contenu et colonnes observées |
|---|---|
| `osm_nodes_quality` | Copie analytique de `osm_nodes.parquet` : `osm_node_id`, `latitude`, `longitude`, `name`, `ref`, `railway`, `public_transport`, `tags_json`. |
| `osm_routes_quality` | Copie de `osm_routes.parquet` : `osm_relation_id`, `line_id`, `route_name_osm`, `route_type`, `from_name_osm`, `to_name_osm`, `network`, `operator`, `colour`, `tags_json`. |
| `osm_line_stops_quality` | Copie de `osm_line_stops.parquet` : `osm_relation_id`, `line_id`, `osm_member_sequence`, `stop_sequence_extracted`, `osm_node_id`, `member_role`, `station_name_osm`, `station_ref_osm`, `latitude`, `longitude`. |
| `osm_route_geometry_quality` | Copie de `osm_route_geometry.parquet` : `osm_relation_id`, `line_id`, `osm_member_sequence`, `osm_way_id`, `point_sequence`, `latitude`, `longitude`. |
| `osm_quality_issues` | Registre des anomalies : identifiants, `run_id`, date UTC, gravité, catégorie, type, table source, ligne, identifiant OSM, description, valeur observée, statut et outil détecteur. Une contrainte unique sur `(run_id, dedupe_key)` empêche les doublons d'anomalie au sein d'une exécution. |
| `osm_quality_runs` | Historique : `run_id`, dates de début/fin, statut, volumes des quatre tables, nombres d'anomalies par gravité, nombre de requêtes SQL et résumé JSON. |

Les quatre tables de données reprennent les schémas effectivement observés dans les fichiers Parquet. Les identifiants OSM et toutes les colonnes d'origine sont conservés.

## Contrôles exécutés dans DuckDB

- Identifiants nuls ou répétés des nœuds et relations.
- Tables Silver vides et relations sans stations ou sans géométrie.
- Identifiants de ligne inattendus et couverture des lignes T1 à T4.
- Coordonnées nulles ou hors limites géographiques globales.
- Clés de séquence répétées et continuité des séquences d'arrêts et de points géométriques.
- Relations de stations ou de géométrie sans relation correspondante, et stations sans nœud.
- Cohérence du `line_id` entre les relations et leurs arrêts/géométries.
- Noms de stations OSM vides, signalés comme avertissement de complétude.

Ces règles vérifient la cohérence interne des exports. Elles ne prouvent pas que les noms, tracés ou séquences OSM correspondent au réseau réel ou à une référence officielle.

## Historisation et sorties

Chaque lancement génère un UUID `run_id`. Les tables OSM sont rechargées à partir des Parquet, mais `osm_quality_runs` et `osm_quality_issues` gardent les exécutions précédentes, y compris les exécutions échouées lorsque la base est accessible. Le CSV `reports/quality/osm_quality_issues.csv` et le rapport `reports/quality/osm_quality_report.md` sont exportés depuis les résultats DuckDB du run courant.

Exécution depuis la racine du dépôt :

```powershell
python src/silver/validate_osm_quality.py
```

Pour interroger la base avec DuckDB Python :

```python
import duckdb

connection = duckdb.connect("data/quality/osm_quality.duckdb", read_only=True)
print(connection.sql("SELECT * FROM osm_quality_runs ORDER BY started_at_utc DESC").df())
print(connection.sql("SELECT * FROM osm_quality_issues ORDER BY detected_at_utc DESC").df())
connection.close()
```
