SELECT * FROM {{ ref('gold_gps_enriched') }} WHERE speed_kmh < 0
