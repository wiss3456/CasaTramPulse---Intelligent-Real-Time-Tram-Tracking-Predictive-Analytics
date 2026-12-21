# Couche Bronze — CasaTram AI

Bronze conserve les données sources sans les transformer : l'export OSM brut
et l'instantané HTML de la page de lignes.

```text
data/bronze/
├── osm/osm_casablanca_tram.json
├── web/casablancatram_lignes.html
└── metadata/
    ├── bronze_manifest.json
    └── web_reference_manifest.json
```

La page CasaBlancaTram est une source secondaire indépendante. Son URL, sa date
de récupération et son empreinte SHA-256 sont conservées dans son manifeste.

Depuis la racine du projet :

```powershell
python src/bronze/ingest_bronze.py
python src/bronze/ingest_web_reference.py
python src/bronze/validate_bronze.py
```

Une page HTML existante n'est pas écrasée si son contenu change. Il faut
conserver ou archiver l'ancien instantané avant d'enregistrer une nouvelle
version, afin de préserver sa provenance.
