# ADR-0003 MVP 搜索索引：PostgreSQL FTS + pg_trgm

- 状态：采纳
- 日期：M1

## 背景

需要同时支持英文关键词、中文（无空格语言）、ISBN/DOI 精确匹配与模糊纠错，同时在 MVP 阶段控制运维复杂度（不因搜索引入额外服务）。

## 决策

- 定义端口 `IndexPort`（`index / delete / search / count`），实现为 `PgSearchIndex`。
- 索引表 `index_doc`：`work_id` 主键 + `title_norm`、`authors`、`identifiers`、`languages[]`、`formats[]`、`access_summary jsonb`、`search_text`（归一 + 中文 bigram token，空格拼接）。
- 检索：
  - FTS：`to_tsvector('simple', search_text)` + `to_tsquery('simple', 'a | b | c')`（OR 语义，避免多词 AND 造成漏召回），`ts_rank` 作为特征；
  - 模糊：`similarity(title_norm, q) > 0.15`、`title_norm ILIKE '%q%'`、`search_text ILIKE '%q%'`；
  - 标识符：`identifiers LIKE '%isbn13:...%'` 精确子串，命中得分最高；
  - 过滤：`languages @> [lang]`、`formats && [fmt]`、`access_summary ? access_type`、年份范围；
  - 索引：GIN(`to_tsvector('simple', search_text)`)、GIN(`title_norm gin_trgm_ops`)、GIN(`languages`)、GIN(`formats`)，迁移 `0001_initial` 中创建。
- 中文处理：文档构造阶段用 `tokenize()` 产出 bigram 并并入 `search_text`，查询侧同样产出 bigram，因此 `史记` 可命中 `史记菁华录`。
- 索引只负责召回候选（`limit=80`），排序由 `Ranker` 基于数据库中的完整候选特征完成。

## 后果与演进

- 索引可直接由数据库重建；`obs index rebuild` 同时清理孤儿文档。
- 当数据量增长到单机 PG 不足时，可替换 `IndexPort` 实现为 OpenSearch，不影响上层。
- 局限：不做同义词/语义召回（Phase 3 用 pgvector 混合检索补齐）。
