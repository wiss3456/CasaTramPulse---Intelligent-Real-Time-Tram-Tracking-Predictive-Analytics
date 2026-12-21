SELECT run_id,trip_id,observed_at
FROM "casatram"."gps_silver"."silver_valid_positions"
GROUP BY run_id,trip_id,observed_at
HAVING count(*) > 1