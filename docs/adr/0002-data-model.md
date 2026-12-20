# ADR-0002 四层数据模型与 ULID 主键

- 状态：采纳
- 日期：M0

## 背景

同一著作存在多个译本、版本、数字资源与获取入口；需要支撑"同一著作一条主结果、详情页展开版本与入口"的产品要求，并为未来实例间元数据交换保留可能。

## 决策

1. 四层模型：`Work`（抽象著作）→ `Edition`（版本/译本）→ `Resource`（某数据源的一条数字资源记录）→ `AccessPoint`（获取入口，含 `access_type` 枚举与验证状态）。
2. 主键使用 26 位 ULID（Crockford Base32，时间有序 + 80bit 随机），由 `obs_core.ulid.new_ulid()` 生成。
3. 强标识符独立建表 `identifier(entity_type, entity_id, kind, value)`：`kind ∈ {isbn13, isbn10, doi, oclc}`，用于精确匹配与归并召回；同时把标识符集合冗余到 `work.identifiers`（JSONB）以便检索与排序。
4. `resource` 以 `(source_id, source_record_id)` 唯一，保证同步与实时入库幂等。
5. 归并审计：`edit_log` 追加写记录每次 `work_created` / `work_merged` 及其分值分解；`work_merge(merged_work_id → target_work_id)` 保证被合并的旧 ID 仍可 301 解析；低置信候选写入 `review_queue` 不自动合并。
6. `access_point` 保存 `status`（pending/valid/broken/unverified）、`last_checked_at`、`http_status`、`latency_ms`，入口更新时按 `(url, access_type)` 保留验证状态。
7. `source_record` 原始记录缓存并入 `resource.raw`（带 `fetched_at` / `ttl_until`），可重建。

## 后果

- 每条源记录对应一个 Edition（按 Work 归并），不同源的同一著作只呈现一条主结果。
- 索引表 `index_doc` 是派生数据，可随时由数据库重建（`obs index rebuild`）。
