# OpenBookSearch 资源发现与获取入口补全 — 开发报告

日期：2026-12-24

## 1. 交付范围

- **Resource Discovery**（`apps/api/obs_api/discovery.py`）：后台异步为缺少可用获取入口的 Work 补全资源；
  ISBN 精确查询优先，其次书名/作者/语言/译名组合查询；结果经 EntityResolver 校验归属，按 Edition 精确关联。
- **版本模型**：继续使用 Work → Edition → Resource → AccessPoint；繁体/原文版入口可选展示但标注版本差异，同系列作品不合并。
- **获取入口结构**：复用 `source_url`（资源详情页）与 `access_points`（实际获取 URL、获取方式、格式、语言、地区、登录/付费/DRM、验证状态）；
  搜索候选入口携带 `edition_id / edition_title / edition_language`，详情页按版本与获取方式分组展示。
- **API**：`POST /api/v1/works/{work_id}/discover?force=...`、`POST /api/v1/works/{work_id}/revalidate`。
- **Web UI**：详情页「获取这本书」区域；无有效入口时显示“暂未找到可用获取入口”，支持人工触发发现与重新验证。
- **连接器**：`verified_links` 读取 `config/verified_resources.yaml`（人工核验 Kobo / HyRead 等无公开 API 平台入口）。

## 2. 当前支持的获取渠道

| 渠道 | 类型 | 获取方式 | 覆盖范围 | 说明 |
| --- | --- | --- | --- | --- |
| Project Gutenberg (`gutenberg`) | 公共版权 | `free_download` | 英文及多语种公版书 | Gutendex 实时 + 官方目录 CSV 兜底 |
| Standard Ebooks (`standardebooks`) | 公共版权 | `free_download` | 精校英文公版书 | OPDS 批量同步（需凭据） |
| Open Library (`openlibrary`) | 数字图书馆 | `free_online_read` / `library_borrow` / `metadata_only` | 广 | 借阅状态由源字段显式映射 |
| Internet Archive (`internetarchive`) | 数字图书馆 | `library_borrow` / `free_download` / `unknown_entitlement` | 广 | 借阅需登录；不绕过限制 |
| DOAB / OAPEN | 开放学术 | `free_download` | 开放获取学术图书 | OAI-PMH 批量同步 |
| 书格 (`shuge`) | 中文古籍 | `free_online_read` | 中文古籍 | 站点公开页面 |
| Google Books (`googlebooks`) | 元数据 | `free_online_read` / `purchase` / `metadata_only` | ISBN 覆盖广 | 匿名配额受限时冷却降级 |
| Swarmholler (`swarmholler`) | 本地目录 | `free_online_read`（arXiv/IACR）/ `metadata_only` 等 | 本地索引 | 非开放目录仅书目信息，无下载链接 |
| Many Copies (`manycopies`) | 在线保存目录 | `metadata_only` | 广泛目录 | 仅书目/DOI 书目页，不暴露 magnet/哈希 |
| Sybil Library (`sybil_library`) | 公共版权 | `free_download`（显式 EPUB）/ `free_online_read` | 164 部英文公版书 | 每小时同步元数据 |
| 人工核验入口 (`verified_links`) | 元数据/人工核验 | `purchase` / `library_borrow` 等显式配置 | 当前 Kobo TW、HyRead TW | 无公开 API 平台，人工登记详情页与条件，不抓取/不猜测 URL |

## 3. 五组验收用例结果

| 用例 | 结果 | 自动化测试 |
| --- | --- | --- |
| Case 1 《圣彼得的葬礼》 | 识别简体 ISBN、繁体译名与日文原名；发现 Kobo（购买/TW/需登录）与 HyRead（借阅/TW/需登录），关联繁体 Edition，不给简体版标免费下载 | `tests/integration/test_discovery.py::test_case1_...`、`tests/adapters/test_adapters.py::test_verified_links_...` |
| Case 2 《傲慢与偏见》 | Gutenberg 英文公版入口只挂英文 Edition；中文译版无免费下载入口，`variant_note` 标注语言不同；搜索主入口带 `edition_language` | `test_case2_pride_english_free_download_not_inherited_by_chinese_edition` |
| Case 3 仅书目信息 | 原搜索结果保留；发现不伪造链接；详情页显示“暂未找到可用获取入口” | `test_case3_metadata_only_work_no_fabricated_links`、E2E 用例 7 |
| Case 4 失效/超时 | 发现源超时快速降级并记录 `failed_sources`，原搜索正常返回；`revalidate` 将 broken 更新并支持恢复 valid | `test_case4_discovery_timeout_degrades_and_revalidate_updates_link_status` |
| Case 5 同系列不同作品 | 福尔摩斯各短篇集保持独立 Work，不共享入口 | `test_series_works_do_not_share_discovered_access_points`、`tests/unit/test_zh_aliases.py` |

## 4. 质量指标基线

指标实现：`packages/eval/obs_eval/metrics.py`（`access_metrics`、`version_match_accuracy`），runner 报告输出 `access_metrics`。
基线文件：`packages/eval/reports/access-baseline.json`。

| 指标 | 定义 | 基线（确定性 E2E 种子集，2 部作品） |
| --- | --- | --- |
| 获取入口覆盖率 | 至少一个有效（非 `metadata_only`/非 `broken`）入口的命中作品 / 命中作品总量 | 0.50（Pride and Prejudice 有入口，The Jungle Book 仅书目） |
| 授权免费下载覆盖率 | 至少一个 `free_download` 入口的命中作品 / 命中作品总量 | 0.50（仅英文公版 Pride） |
| 入口有效率 | `valid / 已探测入口` | 基线未探测（`null`）；探测任务运行后统计 |
| 版本匹配准确率 | 链接关联到正确 Edition 的比例 | 结构关联率 1.00；验收样例抽检 3/3 = 1.00 |
| 发现延迟 | 后台发现 P50/P95 | 搜索响应不等待发现；单源超时上限 1.8s，缓存 TTL 6h/10m |

## 4.1 跨语言书名/作者自动解析（不依赖手工对照表）

- `apps/api/obs_api/translation.py` 扩展为 `TranslationLookup.lookup()`：从 Wikidata 图书/著作实体取得
  **多语言书名 label/alias**、**作者（P50）多语言姓名**与 **QID**；结果缓存 7 天（空结果 10 分钟）。
- `config/aliases.yaml` 仅保留为少量高频别名/纠错的快速路径；未登记的图书走自动解析：
  - 搜索阶段：零结果或结果缺少可用获取入口且无手工别名命中时，自动用其它语言书名重试，
    并将 QID 写入已有 Work；重试召回记录携带同一 QID 后自动归并到该 Work（`wikidata:Q...` 强标识符）。
  - 资源发现阶段：自动解析当前 Work 的其它语言书名/作者，扩展发现查询，并用译名+作者匹配校验候选；
    发现结果写入 QID 与对应语言 Edition。
  - 本地索引与排序纳入 Edition 标题，已发现的其它语言版本可通过对应语言书名检索。
- 这样新增图书不再需要逐条手工登记中外对照；只有 Wikidata 未收录或平台无公开接口的条目需要人工补充。

## 5. 已知限制

1. **Kobo / HyRead 无公开检索 API**：当前仅支持人工核验条目，不能自动发现全站资源；若平台提供授权 API 应优先开发正式连接器。
2. **自动发现依赖源站实际返回**：没有开放接口的出版社/图书馆无法自动覆盖；不会根据书名/ISBN 猜测 URL。
3. **价格/库存/可借状态**：来自源字段或人工登记，可能滞后；通过 Availability Checker、`revalidate` 与用户反馈更新。
4. **DRM/地区限制**：仅在源字段或人工核验明确时展示；未知时显示“DRM 未确认”，不做推断。
5. **Edition 复用**：发现路径按 ISBN 或同语言同标题复用 Edition；普通多源入库仍按各源记录保留独立 Edition（历史行为未改动）。
6. **缓存**：资源发现缓存为进程内 TTL（单实例）；多实例部署时各实例独立缓存，可通过 `force=true` 绕过。
7. **后台发现触发**：仅对搜索结果页中缺少可用入口的作品调度；已被判定有可用入口的作品需手动“重新发现获取渠道”。
