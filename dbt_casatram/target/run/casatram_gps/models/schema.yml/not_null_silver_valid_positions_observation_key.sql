
    
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  
    
    



select observation_key
from "casatram"."gps_silver"."silver_valid_positions"
where observation_key is null



  
  
      
    ) dbt_internal_test