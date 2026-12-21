-- 交叉断言：dbt SQL 算出的口径列 == criteria.py 算出的期望（seeds/expected_criteria.csv，build_seeds.py 生成）
select
    e.position_uid,
    e.expect_major_unlimited, act.major_unlimited,
    e.expect_major_cs, act.major_cs,
    e.expect_degree_ok, act.degree_ok,
    e.expect_fresh_ok, act.fresh_ok,
    e.expect_deadline, act.deadline,
    e.expect_is_active, act.is_active
from {{ ref('expected_criteria') }} e
left join (
    select p.position_uid, p.major_unlimited, p.major_cs, p.degree_ok, p.fresh_ok, a.deadline, a.is_active
    from {{ ref('stg_positions') }} p
    inner join {{ ref('stg_announcements') }} a on a.url = p.announcement_url
) act on act.position_uid = e.position_uid
where act.position_uid is null
   or act.major_unlimited <> e.expect_major_unlimited
   or act.major_cs <> e.expect_major_cs
   or act.degree_ok <> e.expect_degree_ok
   or act.fresh_ok <> e.expect_fresh_ok
   or coalesce(cast(act.deadline as varchar), '') <> coalesce(cast(e.expect_deadline as varchar), '')
   or act.is_active <> e.expect_is_active
