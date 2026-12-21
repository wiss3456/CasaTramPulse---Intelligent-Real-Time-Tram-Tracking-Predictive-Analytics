
  create view "casatram"."gps_gold"."live_gold_line_metrics_hourly__dbt_tmp"
    
    
  as (
    
SELECT date_trunc('hour',observed_at) AS hour_utc,
       line_id,
       count(*) AS gps_observations,
       count(DISTINCT vehicle_id) AS active_vehicles,
       round(avg(speed_kmh)::numeric,2) AS avg_declared_speed_kmh,
       round(avg(calculated_speed_kmh)::numeric,2) AS avg_calculated_speed_kmh,
       count(*) FILTER (WHERE status='DWELLING') AS dwelling_observations,
       count(*) FILTER (WHERE status='TURNAROUND') AS turnaround_observations
FROM "casatram"."gps_silver"."live_silver_valid_positions"
GROUP BY 1,2
  );