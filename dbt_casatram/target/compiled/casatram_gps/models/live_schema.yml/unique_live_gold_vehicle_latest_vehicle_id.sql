
    
    

select
    vehicle_id as unique_field,
    count(*) as n_records

from "casatram"."gps_gold"."live_gold_vehicle_latest"
where vehicle_id is not null
group by vehicle_id
having count(*) > 1


