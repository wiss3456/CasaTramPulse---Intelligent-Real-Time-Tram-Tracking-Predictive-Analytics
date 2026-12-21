SELECT * FROM {{ ref('silver_positions') }} WHERE quality_status<>'VALID'
