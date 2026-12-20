# 数据源核查记录：OAPEN Library

| 项 | 内容 |
| --- | --- |
| 连接器 ID | `oapen` |
| 类型 | 开放学术图书（`open_access`） |
| 接入方式 | OAI-PMH：`https://library.oapen.org/oai/request`（`verb=ListRecords&metadataPrefix=oai_dc`，游标为 `resumptionToken`） |
| 主页 | https://www.oapen.org |
| 元数据许可 | 各书目 `dc:rights` 显式给出（CC BY / CC BY-NC-ND 等），保留到 `metadata_license` |
| 访问条款 | OAI-PMH 公开协议接口；不绕过任何访问控制 |
| 限流（自设） | 20 次/分钟，burst 2；单请求超时 15s |
| 能力 | 批量同步：是；实时搜索：否 |
| 支持语言 | 多语言（与 DOAB 类似） |
| 提供访问类型 | `free_download`（OAPEN 为开放获取图书库，入口 URL 由 `dc:identifier` 显式给出） |

## 字段映射

与 DOAB 共用 `packages/adapters/obs_adapters/oai_common.py` 的 `OAIAdapter` 基类，字段映射规则见 `docs/sources/doab.md`。
差异仅在于：OAI 端点、manifest 的 `homepage` / `domains` / `id`。

## 已知限制

- 与 DOAB 存在大量重叠书目：通过 ISBN / DOI 强标识符自动归并，两个源的资源挂到同一 Work 下（详情页分别展示）。
- 同步分页与断点续跑机制同 DOAB。

## 核查结论

与 DOAB 互补的开放获取学术图书记录来源，通过 OAI-PMH 批量同步（M2 优先级 6）。
