-- stg_positions 里不允许出现 expected_criteria 没列出的岗位（去重后数量必须一致）
select p.position_uid
from {{ ref('stg_positions') }} p
left join {{ ref('expected_criteria') }} e on e.position_uid = p.position_uid
where e.position_uid is null
