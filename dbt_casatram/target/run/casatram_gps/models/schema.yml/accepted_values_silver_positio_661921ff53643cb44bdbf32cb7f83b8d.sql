
    
    select
      count(*) as failures,
      count(*) != 0 as should_warn,
      count(*) != 0 as should_error
    from (
      
    
  
    
    

with all_values as (

    select
        quality_status as value_field,
        count(*) as n_records

    from "casatram"."gps_silver"."silver_positions"
    group by quality_status

)

select *
from all_values
where value_field not in (
    'VALID','MISSING_ID','INVALID_TIMESTAMP','INVALID_COORDINATES','INVALID_SPEED','INVALID_DISTANCE','INVALID_SOURCE','DUPLICATE'
)



  
  
      
    ) dbt_internal_test