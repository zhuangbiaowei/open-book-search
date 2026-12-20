# ADR-0006 access_type 真实性与禁止推断

- 状态：采纳（Phase 1 已实施）
- 日期：M0

## 决策

1. `access_type` 为严格枚举，共 7 个值：`free_download`、`free_online_read`、`library_borrow`、`institutional_subscription`、`purchase`、`metadata_only`、`unknown_entitlement`。
2. 非 `unknown_entitlement` 的取值必须来自数据源显式字段或站点本身性质的可核查声明，代码中禁止启发式推断；无法确认时一律 `unknown_entitlement`。
3. 具体到各连接器：
   - Gutenberg / Standard Ebooks：源本身为公共版权/开放目录，`manifest.access_types = (free_download,)`；
   - Open Library：由 `ebook_access` 字段映射；`printdisabled` 映射为 `library_borrow` 且 `requires_auth=true`；
   - Internet Archive：由 `collection` 映射（`inlibrary/printdisabled/lending` → `library_borrow`；`opensource` → `free_download`；其余 → `unknown_entitlement`）；
   - Google Books：`viewability=ALL_PAGES` 且 epub/pdf 可用 → `free_online_read`；有 `buyLink` → `purchase`；否则 `metadata_only`（**不把预览/下载链接当作免费下载**）；
   - DOAB / OAPEN：源目录仅收录开放获取图书，`dc:rights` 保留到 `metadata_license`；
   - 书格：站点页面免费可读 → 保守标记 `free_online_read`，不标记 `free_download`。
4. 未通过 manifest 声明校验的 `access_type` 在契约测试中直接失败；UI 必须展示"最近验证时间"与"权利状态尚未确认"文案。

## 后果

- 入口是否免费不会被错误声明；代价是部分数据源（如 Internet Archive 未标注 collection 的条目）只显示 `unknown_entitlement`，需要通过反馈/复核逐步补充依据。
