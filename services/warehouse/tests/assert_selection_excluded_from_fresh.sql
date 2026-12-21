-- 口径断言：选聘/选调/遴选/调动/在职在编 不算应届可报（DES-01 C12）
select position_uid, target_raw, fresh_ok
from {{ ref('stg_positions') }}
where (
        target_raw like '%选聘%' or target_raw like '%选调%' or target_raw like '%遴选%'
        or target_raw like '%调动%' or target_raw like '%在职在编%'
        or target_raw like '%在编人员%' or target_raw like '%在编在职%'
    )
  and fresh_ok
