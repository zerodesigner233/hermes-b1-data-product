{{ config(materialized='view') }}

-- 口径 SQL 与 hermes_warehouse/criteria.py 对齐（DES-01 §3 C1–C13、C19）：
--   class_ul  = “计算机类不限/类内不限/...”  → major_unlimited=false, major_cs=true
--   plain_ul  = “专业不限/不限专业/专业要求:不限”或整串“不限/无” → major_unlimited=true, major_cs=false
--   其余 → major_cs = 命中计算机相关关键词
with src as (
    select * from {{ ref('raw_positions') }}
),
normalized as (
    select
        trim(position_uid) as position_uid,
        trim(announcement_url) as announcement_url,
        trim(source) as source,
        nullif(trim(coalesce(region, '')), '') as region,
        trim(unit) as unit,
        trim(name) as name,
        try_cast(headcount as integer) as headcount,
        nullif(trim(coalesce(education_raw, '')), '') as education_raw,
        nullif(trim(coalesce(major_raw, '')), '') as major_raw,
        nullif(trim(coalesce(target_raw, '')), '') as target_raw,
        trim(dedupe_key) as dedupe_key,
        try_cast(first_seen as timestamptz) as first_seen,
        try_cast(last_seen as timestamptz) as last_seen,
        replace(replace(coalesce(major_raw, ''), ' ', ''), '　', '') as m,
        replace(replace(coalesce(education_raw, ''), ' ', ''), '　', '') as e,
        replace(replace(coalesce(target_raw, ''), ' ', ''), '　', '') as t0
    from src
),
joined as (
    select
        p.*,
        replace(replace(
            case when p.t0 <> '' then p.t0 else coalesce(a.title, '') end, ' ', ''), '　', '') as ts,
        a.title as announcement_title
    from normalized p
    left join {{ ref('stg_announcements') }} a on a.url = p.announcement_url
),
flagged as (
    select
        *,
        regexp_matches(m, '(计算机类|计算机相关专业类|工学类|电子信息类)(内)?不限|类内不限') as class_ul,
        (regexp_matches(m, '专业(要求)?[:：]?不限|不限专业|专业不限') or m in ('不限', '无')) as plain_ul,
        regexp_matches(m, '计算机|软件工程|软件技术|网络工程|信息安全|网络空间安全|电子信息|数据科学|人工智能|物联网|数字媒体技术') as cs_kw,
        case
            when e = '' then false
            when e like '%学历不限%' or e like '%不限学历%' or e like '%学历要求不限%' then true
            when regexp_matches(e, '(本科|大学本科)\s*(学历)?\s*[（(]?\s*(及以上|以上|或以上)') then true
            when regexp_matches(e, '(大专|专科)\s*(学历)?\s*[（(]?\s*(及以上|以上|或以上)') then true
            when e like '%仅限硕士%' or e like '%仅限博士%' or e like '%仅限研究生%' or e like '%硕士及以上%'
                or e like '%博士及以上%' or e like '%硕士研究生及以上%' or e like '%博士研究生%' then false
            when e like '%本科%' then true
            when e like '%高层次%' or e like '%人才引进%' or e like '%博士%' then false
            when e like '%硕士研究生%' or e like '%研究生%' or e like '%硕士%' or e like '%博士%' then false
            else false
        end as degree_ok,
        case
            when ts like '%选聘%' or ts like '%选调%' or ts like '%遴选%' or ts like '%调动%'
                or ts like '%在职在编%' or ts like '%在编人员%' or ts like '%在编在职%' then false
            when regexp_matches(ts, '应届|高校毕业生|毕业生|\d{4}\s*[届年]\s*毕业|\d{4}\s*[-—~～至]\s*\d{4}\s*届|\d{4}\s*届') then true
            else false
        end as fresh_ok
    from joined
),
computed as (
    select
        position_uid,
        announcement_url,
        source,
        region,
        unit,
        name,
        headcount,
        education_raw,
        major_raw,
        target_raw,
        degree_ok,
        fresh_ok,
        (not class_ul and (plain_ul or m in ('不限', '无'))) as major_unlimited,
        (class_ul or (not (plain_ul or m in ('不限', '无')) and cs_kw)) as major_cs,
        dedupe_key,
        first_seen,
        last_seen
    from flagged
),
deduped as (
    -- 跨来源去重：同 dedupe_key 只保留 first_seen 最早的一条（DES-01 C19 / 幂等 I3）
    select
        *,
        row_number() over (partition by dedupe_key order by first_seen, announcement_url, position_uid) as rn
    from computed
)
select
    position_uid,
    announcement_url,
    source,
    region,
    unit,
    name,
    headcount,
    education_raw,
    major_raw,
    target_raw,
    degree_ok,
    fresh_ok,
    major_unlimited,
    major_cs,
    (major_unlimited or major_cs) as match,
    dedupe_key,
    first_seen,
    last_seen
from deduped
where rn = 1
