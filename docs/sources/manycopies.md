# 数据源核查记录：Many Copies（`manycopies`）

| 项 | 内容 |
| --- | --- |
| 连接器 ID | `manycopies` |
| 类型 | 在线保存目录 / 书目元数据（`metadata`） |
| 数据来源 | [Many Copies](https://manycopies.org)（0xSero / Sybil Solutions 维护的在线书库与保存网络） |
| 接入方式 | 实时搜索：公开只读 JSON 接口 `GET https://manycopies.org/find?group=catalog&q=<query>&offset=<n>`（每页固定 20 行） |
| 主页 | https://manycopies.org |
| 元数据许可 | `mixed_item_licenses`（目录聚合自 Anna's Archive / LibGen / PubMed Central 等，条目许可各异） |
| 访问条款 | 站点公开可访问、无认证；只调用其公开 `/find` 只读接口，不下载文件、不访问 BitTorrent 网络 |
| 限流（自设） | 30 次/分钟，burst 3；单请求超时 6s |
| 能力 | 实时搜索：`keyword` `title` `author`；不支持 ISBN 检索；不支持批量同步 |
| 支持语言 | en, zh, fr, de, es, it, pt, nl, ru, ja（按条目 `lang` 归一） |
| 提供访问类型 | `metadata_only`（有 DOI 时指向 `https://doi.org/<doi>` 书目页；无 DOI 条目无获取入口） |

## 访问类型策略（与《产品规划》"尊重知识产权"一致）

| 源字段 / 条目 | OBS 处理 |
| --- | --- |
| `title` / `author` / `year` / `lang` / `format` / `doi` / `source_id` | 映射为 `AdapterRecord` 书目字段 |
| `doi` | 生成 `metadata_only` 入口 `https://doi.org/<doi>` |
| `status`（seeding/complete/preserved） | 仅写入 `extra.preservation_status`，**不生成下载入口** |
| `btih` / torrent / magnet / 文件哈希 | **完全丢弃**，不落库、不出现在 `extra` 或访问入口中 |
| 版权受限目录条目（Anna's Archive / LibGen 等） | 仅作为书目信息（`metadata_only`），不输出下载链接 |

> 说明：Many Copies 的保存网络本身涉及受版权保护文件的 P2P 保存；本连接器只使用其公开目录检索结果中的**书目元数据**
> （与已有 `swarmholler` 本地目录连接器的策略一致），**不解析、不转发、不暴露任何 magnet / 种子 / 文件哈希入口**。
> 如需使用其保存网络，请直接访问站点并自行确认使用权限。

## 字段映射

| `/find?group=catalog` 字段 | OBS 字段 | 说明 |
| --- | --- | --- |
| `source_id` / `record_id` / `key` | `source_record_id` | 如 `libgenrs:fiction:2293`、`md5:...` |
| `title` | `title` | 空标题行跳过 |
| `author` | `authors` | 去掉 `· Journal` 后缀，按 `;` 拆分；过滤 `Multiple authors` |
| `lang` | `language` | 归一化为 ISO 639-1（`English` → `en`） |
| `year` | `published_year` | `parse_year` 归一；`0` / 非公元年份为 None |
| `format` | `formats` | `epub`/`pdf`/`wml` 等经 `normalize_format` 映射 |
| `doi` | `doi` + `metadata_only` 入口 | 归一化 DOI；指向 doi.org 书目页 |
| `kind` / `status` | `extra.kind` / `extra.preservation_status` | 仅调试展示 |

## 已知限制

- `/find` 的 `catalog` 查询要求至少 2 个字符；1 个字符的查询直接返回空结果，不发起请求。
- 接口每次固定返回 20 行，`offset` 翻页；无总数/`total` 字段（`total=None`）。
- 搜索排序由源站相关性决定，OBS 仍会对结果执行本地相关性门控与排序。
- 接口为公开只读端点，可能限流或变更；故障时由网关熔断与 `partial` 降级处理，不影响其他数据源。

## 核查结论

公开可访问的只读书目检索端点，适合作为"广泛目录发现"来源；按 OBS 知识产权策略仅接入书目元数据与 DOI 书目页，
不接入任何文件下载或 P2P 入口。是否启用可通过 `config/sources.yaml` 的 `enabled` 开关控制。
