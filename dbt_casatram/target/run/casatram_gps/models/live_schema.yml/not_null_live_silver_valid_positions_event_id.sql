
    
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  
    
    



select event_id
from "casatram"."gps_silver"."live_silver_valid_positions"
where event_id is null



  
  
      
    ) dbt_internal_test