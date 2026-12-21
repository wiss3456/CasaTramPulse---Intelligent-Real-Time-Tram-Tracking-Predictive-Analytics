# Rapport de qualité des références HTML CasaTram

## 1. Résumé exécutif

Le contrôle a lu 4 ligne(s) de référence et 108 station(s). Il a produit 3 constat(s) : 0 Critical, 0 High, 0 Medium et 3 Low.
Ce rapport vérifie la qualité interne et la traçabilité de l'extraction HTML. Il ne certifie ni l'exactitude officielle du réseau ni la réalité terrain.

## 2. Fichiers analysés et statistiques

- Outils de profilage : Pandas + PyArrow.
- Références de lignes : `data/silver/reference/reference_lines.csv` (4 ligne(s).)
- Références de stations : `data/silver/reference/reference_line_stops.csv` (108 station(s)).
- Manifeste de provenance consulté : `data/bronze/metadata/web_reference_manifest.json`.
- Identifiants de lignes trouvés : T1, T2, T3, T4.

| Ligne | Annoncé | Extrait déclaré | Lignes de stations présentes |
|---|---:|---:|---:|
| T1 | 36 | 36 | 36 |
| T2 | 33 | 33 | 33 |
| T3 | 20 | 20 | 20 |
| T4 | 19 | 19 | 19 |

## 3. Contrôles techniques

### A. Structure des fichiers et colonnes
- reference_lines.csv : 4 lignes, 15 colonnes ; 0 colonne(s) obligatoire(s) absente(s), 0 supplémentaire(s).
- reference_line_stops.csv : 108 lignes, 16 colonnes ; 0 colonne(s) obligatoire(s) absente(s), 0 supplémentaire(s).

### A. Complétude, types simples et qualité du texte
- Valeurs obligatoires, identifiants de lignes, espaces, caractères invisibles et signes d'encodage vérifiés.

### Profilage tabulaire (Pandas et PyArrow)
- PyArrow a matérialisé les deux tables en Arrow : lignes (line_id:large_string, terminus_start:large_string, terminus_end:large_string, announced_station_count:large_string, announced_count_basis:large_string, extracted_station_count:large_string, count_difference_extracted_minus_announced:large_string, source_order_id:large_string, source_name:large_string, source_status:large_string, source_url:large_string, source_snapshot_path:large_string, source_sha256:large_string, retrieved_at_utc:large_string, verification_status:large_string) ; stations (line_id:large_string, source_order_id:large_string, stop_sequence:large_string, sequence_basis:large_string, station_name_reference:large_string, station_slug:large_string, station_url:large_string, href_line_id:large_string, url_line_matches_context:large_string, source_name:large_string, source_status:large_string, source_url:large_string, source_snapshot_path:large_string, source_sha256:large_string, retrieved_at_utc:large_string, verification_status:large_string).
- Profil tabulaire Pandas : stations par ligne={'T1': 36, 'T2': 33, 'T3': 20, 'T4': 19}; séquences (count/min/max/nunique)={'T1': {'count': 36, 'min': 1, 'max': 36, 'nunique': 36}, 'T2': {'count': 33, 'min': 1, 'max': 33, 'nunique': 33}, 'T3': {'count': 20, 'min': 1, 'max': 20, 'nunique': 20}, 'T4': {'count': 19, 'min': 1, 'max': 19, 'nunique': 19}}; cellules nulles pandas={'reference_lines': 0, 'reference_line_stops': 0}.

### B. Identifiants et séquences
- Séquences positives, unicité, départ à 1 et continuité vérifiés par ligne.

### E. Traçabilité et snapshot
- Provenance, dates, snapshot, hash SHA-256, manifeste et cohérence entre les CSV contrôlés.

## 4. Contrôles métier et sémantiques

### B. Doublons exacts et potentiels
- Doublons de noms séparés entre correspondances exactes et ressemblances normalisées ; slugs contrôlés par ligne.

### C. Volumes annoncés et extraits
- Compteurs annoncés, extraits, lignes réelles et formule de différence comparés sans nombres attendus codés en dur.

### D. Cohérence des terminus
- Terminus comparés avec une normalisation tolérante des accents, tirets, apostrophes et espaces.

### F. URLs, slugs et ligne associée
- HTTPS, domaine, slug, identifiant de ligne issu de l'URL et indicateur de contexte recalculé.

### G. Cohérence entre fichiers
- Présence des lignes des deux côtés et cohérence entre référence des lignes et référence des stations contrôlées.

### G. Correspondances possibles entre lignes
- Noms et slugs partagés entre lignes listés comme correspondances potentielles, sans fusion.

### G. Cas Idriss documenté
- Le cas Idriss est traité comme deux stations distinctes avec URL de détail réutilisée.

## 5. Anomalies classées par gravité

### Critical (0)
Aucune.

### High (0)
Aucune.

### Medium (0)
Aucune.

### Low (3)
- `HTMLQ-0001` — **E_traceability / all_rows_pending_review** — Toutes les lignes restent en pending_manual_review, ce qui est cohérent avec une source non certifiée à ce stade. (ligne : non spécifiée ; station : non spécifiée ; statut : `detected`).
- `HTMLQ-0002` — **F_urls / shared_or_reused_station_url** — Le slug détaillé idriss-el-allam-el-harti est partagé entre plusieurs lignes : T3: Idriss El Allam | T4: Idriss El Harti. Ce signalement ne conclut pas que les stations sont identiques. (ligne : T3, T4 ; station : T3: Idriss El Allam | T4: Idriss El Harti ; statut : `confirmed`).
- `HTMLQ-0003` — **G_known_case / idriss_distinct_stations_reused_detail_url** — Cas connu : Idriss El Allam (T3) et Idriss El Harti (T4) sont deux stations distinctes reliées par correspondance ; leur page détaillée réutilise le slug. Ne pas les fusionner, renommer ou réaffecter. (ligne : T3, T4 ; station : Idriss El Allam | Idriss El Harti ; statut : `confirmed`).

## 6. Anomalies par ligne

### T1
Aucun constat associé à cette ligne.

### T2
Aucun constat associé à cette ligne.

### T3
- `HTMLQ-0002` (Low, shared_or_reused_station_url) : Le slug détaillé idriss-el-allam-el-harti est partagé entre plusieurs lignes : T3: Idriss El Allam | T4: Idriss El Harti. Ce signalement ne conclut pas que les stations sont identiques.
- `HTMLQ-0003` (Low, idriss_distinct_stations_reused_detail_url) : Cas connu : Idriss El Allam (T3) et Idriss El Harti (T4) sont deux stations distinctes reliées par correspondance ; leur page détaillée réutilise le slug. Ne pas les fusionner, renommer ou réaffecter.

### T4
- `HTMLQ-0002` (Low, shared_or_reused_station_url) : Le slug détaillé idriss-el-allam-el-harti est partagé entre plusieurs lignes : T3: Idriss El Allam | T4: Idriss El Harti. Ce signalement ne conclut pas que les stations sont identiques.
- `HTMLQ-0003` (Low, idriss_distinct_stations_reused_detail_url) : Cas connu : Idriss El Allam (T3) et Idriss El Harti (T4) sont deux stations distinctes reliées par correspondance ; leur page détaillée réutilise le slug. Ne pas les fusionner, renommer ou réaffecter.

## 7. Vérifications humaines encore nécessaires

Aucun constat n'est explicitement en attente de revue humaine.

Le cas Idriss El Allam (T3) et Idriss El Harti (T4) est conservé comme deux stations distinctes ; le slug de détail réutilisé est documenté et ne déclenche pas une erreur d'affectation.

## 8. Limites

- Les contrôles portent sur la structure, la cohérence interne et les éléments de provenance accessibles localement.
- Une ressemblance de noms ou un slug partagé est un indice à examiner, pas la preuve que deux lignes désignent une même station.
- Les comparaisons terminus/slug sont heuristiques et ne corrigent jamais les valeurs.
- La page HTML est une source secondaire indépendante, non certifiée officiellement dans ce contrôle.
- Le script ne consulte ni OSM ni le PDF et ne garantit pas l'exhaustivité par rapport au réseau réel.

## 9. Conclusion sur la qualité de la source HTML

La source peut être considérée exploitable pour une référence de travail si les constats High/Critical sont résolus et si les constats Medium pertinents sont examinés. Ce résultat mesure la cohérence des fichiers extraits ; il ne constitue pas une validation officielle des stations.

## Totaux des constats

- Critical : 0
- High : 0
- Medium : 0
- Low : 3
- Fichier détaillé des anomalies : `reports/quality/html_quality_issues.csv`.
