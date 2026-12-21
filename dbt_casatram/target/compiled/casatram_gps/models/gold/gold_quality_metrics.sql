SELECT run_id, source_date, quality_status, count(*) AS observations
FROM "casatram"."gps_silver"."silver_positions"
GROUP BY run_id,source_date,quality_status