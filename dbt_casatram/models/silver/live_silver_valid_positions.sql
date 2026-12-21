{{ config(materialized='view') }}
SELECT *
FROM {{ ref('live_silver_positions') }}
WHERE quality_status='VALID'
