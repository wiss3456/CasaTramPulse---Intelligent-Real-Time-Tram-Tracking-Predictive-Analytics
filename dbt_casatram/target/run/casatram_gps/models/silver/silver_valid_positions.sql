
  
    

  create  table "casatram"."gps_silver"."silver_valid_positions__dbt_tmp"
  
  
    as
  
  (
    SELECT * FROM "casatram"."gps_silver"."silver_positions" WHERE quality_status='VALID'
  );
  