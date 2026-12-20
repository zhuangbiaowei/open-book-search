# 数据源核查记录：书格（shuge.org）

| 项 | 内容 |
| --- | --- |
| 连接器 ID | `shuge` |
| 类型 | 中文古籍（`chinese_classics`） |
| 接入方式 | WordPress REST：`/wp-json/wp/v2/search?search=...`（检索）+ `/wp-json/wp/v2/portfolio/{id}`（补全详情） |
| 主页 | https://www.shuge.org |
| 元数据许可 | 站点内容许可（`metadata_license = shuge_site_terms`），来源与链接在页面展示；不转载站点图片或文件 |
| 访问条款 | 站点公开可访问；仅调用其公开 REST 接口，控制请求频率；不抓取页面 HTML |
| 限流（自设） | 20 次/分钟，burst 2；`detail_limit` 默认 6（每页搜索结果只补全前 6 条详情，控制对源站请求数） |
| 能力 | 实时搜索：`keyword` `title`；批量同步：否 |
| 支持语言 | zh |
| 提供访问类型 | `free_online_read`（指向条目页面的在线阅读入口）；不标记为 `free_download`（避免推断） |

## 字段映射

| 源字段 | OBS 字段 |
| --- | --- |
| `id` | `source_record_id` |
| `title`（search 返回字符串；portfolio 返回 `title.rendered`） | `title`（去 HTML） |
| `excerpt.rendered` | `description`（去 HTML） |
| `date` | `published_year` |
| `link` / `url` | `source_url` 与 `free_online_read` 入口 URL |
| `subtype == "portfolio"` | 书格的书目条目均为 portfolio 类型 |

## 已知限制

- 书格是分享站点而非标准书目库：无 ISBN / DOI / 出版社字段，作者信息在正文中，暂不解析。
- 详情补全失败（404/超时）时回退为搜索接口给出的最小记录（标题 + 链接）。
- 搜索关键词为中文时效果最好；英文查询由 QueryPlanner 仍会路由到该源（keyword 兜底）。

## 核查结论

中文古籍与开放文献场景的补充来源，公开 REST 接口可用，访问类型保守标记为免费在线阅读（M2 优先级 7）。
