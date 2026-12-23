# 数据源核查记录：Open Library

| 项 | 内容 |
| --- | --- |
| 连接器 ID | `openlibrary` |
| 类型 | 数字图书馆 / 书目元数据（`digital_library`） |
| 接入方式 | `https://openlibrary.org/search.json`（只读检索接口） |
| 主页 | https://openlibrary.org |
| 元数据许可 | Open Library 元数据声明为 CC0 / 公共领域为主（数据贡献者另有声明时以源页面为准） |
| 访问条款 | 公开只读 API，无需认证；官方建议设置 User-Agent 并控制频率 |
| 限流（自设） | 60 次/分钟，burst 5；单请求超时 4s |
| 能力 | 实时搜索：`keyword` `title` `author` `isbn` `publisher` `year`；批量同步：否（DuckDB/全量转储不在 MVP 范围） |
| 支持语言 | 多语言（en, zh, fr, de, es, it, pt, ru, ja, ko, ar, hi 等） |
| 提供访问类型 | `free_online_read` / `library_borrow` / `metadata_only`——依据 `ebook_access` 字段显式映射，不推断 |

## 访问类型映射（关键规则）

| `ebook_access` | OBS `access_type` | 入口 URL | 说明 |
| --- | --- | --- | --- |
| `public` | `free_online_read` | `https://archive.org/details/{ia[0]}` | 公共扫描件在线阅读；若无 IA 标识则回退到 Open Library 作品页 |
| `borrowable` | `library_borrow` | `https://archive.org/details/{lending_identifier_s or ia[0]}`，`requires_auth=true` | 受控数字借阅 |
| `printdisabled` | `library_borrow` | Open Library 作品页，`requires_auth=true` | 仅无障碍服务可用，需要登录 |
| 其他 / `no_ebook` | `metadata_only` | Open Library 作品页 | 仅书目信息 |

## 字段映射

| 源字段 | OBS 字段 |
| --- | --- |
| `key` | `source_record_id`（去掉 `/works/` 前缀），`source_url` |
| `title` / `subtitle` | `title` / （subtitle 保留在 extra） |
| `author_name` | `authors` |
| `first_publish_year` | `published_year` |
| `isbn[]` | 校验通过的第一个 ISBN-13 与 ISBN-10 → `isbn13` / `isbn10` |
| `language[]` | 映射为 ISO 639-1（如 `eng` → `en`） |
| `subject[]` | `subjects`（取前 10 条） |
| `cover_i` | `cover_url = https://covers.openlibrary.org/b/id/{cover_i}-M.jpg` |

## 多语言与简繁查询（实现说明）

- 查询词由 `chinese_variants()`（简繁）与 `AdapterQuery.alternatives`（别名/多语言译名）共同展开：
  字段查询形如 `title:("Bible" OR "圣经" OR "聖經" OR "聖書" OR "Biblia" ...)`，自由文本形如 `A OR B OR ...`。
- **中日韩译文补充查询**：当展开后的变体包含中日韩文字时，除主查询外并行追加一次
  `q=title:("圣经" OR "聖經" OR "聖書" OR "圣书" OR "バイブル")`（`limit` 默认 12，见 `options.cjk_supplement_limit`），
  并按「每种语言取第一条」把补充结果插入返回序列前部，避免被网关的每源采纳上限（默认 8）截断或埋在宽泛排序之后。
- 实测（`q=Bible`）：补充查询 0.57s 返回 41 条，含 `聖書`(jpn)、`圣经`(chi) 等译本记录。

## 已知限制

- `/works` 级记录不是具体版本，`edition_key` 未展开；MVP 将每条源记录映射为独立 Edition 挂在归并后的 Work 下。
- 不提供 DOI 检索。
- 网络可达性在部分区域不稳定；失败时由网关标记 `partial`。

## 核查结论

许可清晰、字段覆盖广、访问类型显式可得，适合作为 ISBN 补齐与借阅入口来源（M1 优先级 2）。
