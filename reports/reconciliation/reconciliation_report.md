# Rapprochement des stations HTML et OSM

## Résumé

- Lignes HTML : 4 ; stations HTML : 108.
- Relations OSM de tramway : 8 ; objets d'arrêt : 214.
- Lignes-relation comparées : 8.
- Correspondances confirmées par nom normalisé : 150.
- Suggestions de noms à vérifier manuellement : 60.
- Stations HTML sans correspondance automatique : 6.
- Objets OSM sans correspondance HTML : 4.
- Correspondances ambiguës : 0.
- Correspondances dont l'ordre concorde avec la direction inférée : 150.

## Résultats par relation OSM

| Ligne | Relation | De → vers (OSM) | Sens inféré | HTML | OSM | Noms confirmés | À vérifier | HTML seul | OSM seul | Ambigus | Ordre cohérent | Statut |
|---|---:|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| T1 | 4497427 | Sidi Moumen → Lissasfa Terminus | reverse | 36 | 36 | 25 | 10 | 1 | 1 | 0 | 25 | review_required |
| T1 | 6852610 | Lissasfa Terminus → Sidi Moumen | forward | 36 | 36 | 25 | 10 | 1 | 1 | 0 | 25 | review_required |
| T2 | 8275661 | Aïn Diab → Sidi Bernoussi | forward | 33 | 33 | 32 | 1 | 0 | 0 | 0 | 32 | review_required |
| T2 | 9518676 | Sidi Bernoussi → Aïn Diab | reverse | 33 | 33 | 32 | 1 | 0 | 0 | 0 | 32 | review_required |
| T3 | 18086821 | Gare de Casa-Port → Hay El Wahda | forward | 20 | 20 | 8 | 12 | 0 | 0 | 0 | 8 | review_required |
| T3 | 18086822 | Hay El Wahda → Gare de Casa-Port | reverse | 20 | 20 | 8 | 12 | 0 | 0 | 0 | 8 | review_required |
| T4 | 18086823 | Mohammed Erradi → Parc de la Ligue Arabe | reverse | 19 | 18 | 10 | 7 | 2 | 1 | 0 | 10 | review_required |
| T4 | 18086824 | Parc de la Ligue Arabe → Mohammed Erradi | forward | 19 | 18 | 10 | 7 | 2 | 1 | 0 | 10 | review_required |

## Interprétation

- Les noms sont comparés après normalisation de casse, accents et ponctuation. Le libellé source reste inchangé.
- Le retrait du mot `Terminus` sert uniquement à proposer une correspondance de nom, sans réécriture.
- Les ressemblances approximatives restent des suggestions `name_candidate_review` ; elles ne sont pas comptées comme correspondances confirmées ni évaluées par leur séquence.
- `similarity_score` est un score lexical heuristique (pas une probabilité) ; le seuil de proposition est configurable et n'a pas été calibré comme modèle de décision.
- Le sens d'une relation est inféré à partir de ses champs OSM `from`/`to` et des terminus HTML. Un sens `unknown` exige une revue.
- L'ordre est comparé de façon relative parmi les noms confirmés ; les numéros absolus peuvent différer si une source contient des arrêts non rapprochés. L'ordre HTML affiché n'est pas présenté comme un ordre officiel certifié.
- La page HTML est une source secondaire et OSM une source cartographique contributive ; ce rapprochement n'établit pas la vérité officielle du réseau.
- Aucune donnée Bronze ou Silver source n'est modifiée, fusionnée ou supprimée.

## Fichiers sources

- `data/silver/reference/reference_lines.csv`
- `data/silver/reference/reference_line_stops.csv`
- `data/silver/osm/osm_routes.csv`
- `data/silver/osm/osm_line_stops.csv`

## Fichiers produits

- `data/silver/reconciliation/station_reconciliation.csv` : détail station par station et relation OSM.
- `data/silver/reconciliation/line_reconciliation.csv` : résumé par relation OSM.
- `reports/reconciliation/reconciliation_report.md` : synthèse lisible.

## Limites

Une correspondance de nom n'atteste ni la position exacte ni l'identité officielle de deux stations. Les écarts d'ordre, noms proches, correspondances entre lignes et stations desservies sur plusieurs lignes doivent être examinés avant de construire Gold.
