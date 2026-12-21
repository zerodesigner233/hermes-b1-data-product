# services/ingest —— B1 采集层（原 P6 并入，不在单独立项）

**状态：ING-01 已完成（采集框架 + qgsydw 适配器迁入 + xls 解析 + 幂等落库 + 死信）；ING-02（API）待做**

职责：配置驱动适配器（qgsydw / 北森 / 国聘或校招宝）→ 原始快照 → 解析（xls 伪装、两行表头、空值）→
`hermes_warehouse.criteria` 统一口径 → upsert 幂等落库（first_seen / last_seen / dedupe_key 唯一）→ 失败进 `DeadLetterQueue`。

## 目录（ING-01 已建）

```
services/ingest/hermes_ingest/
  adapters/base.py      # AdapterConfig / AnnouncementRecord / PositionRecord / ListItem；SourceAdapter（fetch_list/fetch_detail/parse_list/parse_detail）
                        # 默认 http：域名级 RateLimiter + UA + retry(3)；测试注入 http_get，不打真实网络
  adapters/qgsydw.py    # GB18030 解码（回退 utf-8/gb18030）、列表/详情解析、报名时间提取→criteria.parse_deadline、岗位表→PositionRecord(dedupe_key)
  xls_parser.py         # 内容嗅探 sniff_format：html_table / delimited；两行表头合并（colspan 展开+逐列合并）；列名别名映射；空单元格→None/''
  store.py              # IngestStore：sqlite upsert（first_seen 不变/last_seen 更新/dedupe_key 冲突更新）；record_failure → DeadLetterQueue；ingest_items 单条失败不炸批次
  tests/                # 17 条离线单测 + fixtures/
    fixtures/qgsydw_list.html, qgsydw_detail_hn001.html        # 列表/详情（GB18030 编码在测试里现转）
    fixtures/positions_disguised_html.xls                      # .xls 实为 HTML 表格
    fixtures/positions_two_row_header.xls                      # 两行表头 + 空值（人数/其他条件）
```

## 截图

- `docs/evidence/e2e/`：Playwright 浏览器 E2E 截图证据（D2 为 audio_analyzer）
- 对应 case study：无（ING-01 未纳入 case study 范围，TODO：EV-01 v2）

## 已知限制

- `.xls` 实为 HTML 表格 → `sniff_format` 按内容嗅探，降级 `html_table` 解析；真 xlsx(OLE2/PK) 抛 `XlsParseError`（报错不猜）。
- 岗位表两行表头（`资格条件 colspan=3` + 第二行 `学历/专业/其他条件`）→ 先展开 colspan 再逐列合并。
- 空单元格：人数空 → `None`（**不是 0**）；专业空 → `''`（criteria.parse_major → reason=empty → major 两列均 false）。
- 429 / 限速：`RateLimiter.per_minute` + `retry(attempts=3)`；不做反爬绕过，北森/国聘走离线导入或 Playwright。
- ING-02 只读 API 未做（`/jobs` / `/stats` / `/reports/latest` + 死信重放端点）。

## 运行

```bash
cd D:/xiangmu/hermes && D:/python/python.exe scripts/run_tests.py    # 含 ingest：137 tests OK
```

## 新增一个源 ≤ 5 步

1. 建 `adapters/<source>.py`，继承 `SourceAdapter`，填 `AdapterConfig(source=..., base_url=..., encoding=...)`；
2. 实现 `parse_list(html) -> list[ListItem]`（相对链接用 `urljoin(base_url, href)`，`source_id` 取文件名 stem）；
3. 实现 `parse_detail(html, url) -> AnnouncementRecord`：标题缺失/无岗位表就抛 `ParseError`（上层会进死信）；
   岗位表解析直接复用 `xls_parser.parse_position_table`，记录构造用 `PositionRecord`（自动算 dedupe_key）；
4. 在 `tests/fixtures/` 放 1 个离线页面 + `tests/` 加解析测试（含"坏页 → 死信"用例）；
5. 在 `adapters/base.py` 的 `SOURCE_ADAPTERS` 加一行映射。

## 已踩坑（写进代码 docstring，别再踩）

- `.xls` 实为 HTML 表格 → `sniff_format` 按内容嗅探，降级 `html_table` 解析；真 xlsx(OLE2/PK) 抛 `XlsParseError`（报错不猜）。
- 岗位表两行表头（`资格条件 colspan=3` + 第二行 `学历/专业/其他条件`）→ 先展开 colspan 再逐列合并。
- 空单元格：人数空 → `None`（**不是 0**）；专业空 → `''`（criteria.parse_major → reason=empty → major 两列均 false）。
- 429 / 限速：`RateLimiter.per_minute` + `retry(attempts=3)`；不做反爬绕过，北森/国聘走离线导入或 Playwright。
- 幂等：同一公告重抓两次 → 行数/关键字段 hash 不变，`first_seen` 保持、`last_seen` 更新（`IngestStore.content_hash` 排除 last_seen）。

依赖：`hermes_platform`（errors / retry：RateLimiter、DeadLetterQueue）+ `hermes_warehouse`（criteria）。
