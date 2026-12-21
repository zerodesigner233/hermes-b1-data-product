-- 口径断言：计算机类不限 ≠ 专业不限（DES-01 C1/C2/C3）
-- 返回行数必须为 0。
select position_uid, major_raw, major_unlimited, major_cs
from {{ ref('stg_positions') }}
where (major_raw like '%计算机类不限%' and (major_unlimited or not major_cs))
   or (major_raw like '%类内不限%' and (major_unlimited or not major_cs))
   or (major_raw like '%专业不限%' and major_raw not like '%计算机类不限%' and not major_unlimited)
