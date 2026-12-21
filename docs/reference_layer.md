# References Silver CasaTram AI

La reference des noms et de l'ordre affiche des stations vient uniquement de
la page HTML CasaBlancaTram. Cette page est une source secondaire independante,
pas une publication de l'operateur. OSM reste une source geographique separee.
Cette extraction ne compare pas encore les resultats a OSM.

## Entree Bronze

- `data/bronze/web/casablancatram_lignes.html` : snapshot HTML sauvegarde.
- `data/bronze/metadata/web_reference_manifest.json` : URL, date et empreinte.

## Extraction

Depuis la racine du projet :

```powershell
python src/bronze/ingest_web_reference.py
python src/silver/extract_web_reference.py
python src/silver/validate_references.py
```

Le premier script recupere la page et la conserve en Bronze. Si un snapshot
different existe deja, il refuse de l'ecraser pour conserver la provenance.
Le deuxieme lit le snapshot local et genere les deux fichiers :

- `data/silver/reference/reference_lines.csv` : lignes, terminus annonces et
  comptages annonces/extraits.
- `data/silver/reference/reference_line_stops.csv` : noms et ordre d'affichage
  des arrets, ligne, URL et provenance.

L'ordre de la page n'est pas presente comme un sens de circulation. Les
incoherences de ligne dans les liens et les ecarts de comptage sont signales,
pas corriges automatiquement. Le validateur controle les fichiers issus du HTML.

## Limites

Les noms et l'ordre refletent la page web au moment de sa capture. La liste
reste a verifier avant de servir de reference finale. Les coordonnees et
geometries du reseau proviennent du pipeline OSM, separement.
