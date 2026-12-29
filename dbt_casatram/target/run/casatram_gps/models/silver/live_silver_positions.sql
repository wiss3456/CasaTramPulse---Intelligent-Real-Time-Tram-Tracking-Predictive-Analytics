
      
        
        
        delete from "casatram"."gps_silver"."live_silver_positions" as DBT_INTERNAL_DEST
        where (event_id) in (
            select distinct event_id
            from "live_silver_positions__dbt_tmp160018617046" as DBT_INTERNAL_SOURCE
        );

    

    insert into "casatram"."gps_silver"."live_silver_positions" ("event_id", "session_id", "vehicle_id", "trip_id", "line_id", "osm_relation_id", "observed_at", "observed_longitude", "observed_latitude", "speed_kmh", "status", "source", "geom", "kafka_topic", "kafka_partition", "kafka_offset", "received_at", "batch_id", "ingested_at", "prev_observed_at", "delta_seconds", "calculated_speed_kmh", "distance_to_rail_m", "quality_status")
    (
        select "event_id", "session_id", "vehicle_id", "trip_id", "line_id", "osm_relation_id", "observed_at", "observed_longitude", "observed_latitude", "speed_kmh", "status", "source", "geom", "kafka_topic", "kafka_partition", "kafka_offset", "received_at", "batch_id", "ingested_at", "prev_observed_at", "delta_seconds", "calculated_speed_kmh", "distance_to_rail_m", "quality_status"
        from "live_silver_positions__dbt_tmp160018617046"
    )
  