# 数据源核查记录：人工核验入口（`verified_links`）

| 项 | 内容 |
| --- | --- |
| 连接器 ID | `verified_links` |
| 类型 | 人工核验的资源入口（`metadata`） |
| 数据来源 | 本地配置 `config/verified_resources.yaml`（不联网） |
| 平台范围 | Kobo（台湾站）、HyRead ebook（台湾）等**没有公开检索 API / 不允许程序化抓取**的电子书平台 |
| 接入方式 | 读取本地 YAML，按 ISBN / 书名 / 作者 / 别名匹配；只返回配置中人工核验过的详情页 URL 与获取条件 |
| 元数据许可 | `curated_manual_verification`（逐条保留来源 URL 与核验说明） |
| 访问条款 | 不抓取页面、不绕过登录/DRM、不猜测或拼接 URL；条目由维护者人工确认后登记 |
| 限流（自设） | 纯本地读取（120 次/分钟仅作上限声明） |
| 能力 | 实时搜索：`keyword` `title` `author` `isbn`；不支持批量同步 |
| 提供访问类型 | 按条目显式配置：`purchase` / `library_borrow` / `free_online_read` / `free_download` / `institutional_subscription` / `metadata_only` |

## 当前条目（需求单 Case 1 样例）

| 平台 | 条目 | 版本/语言 | 获取方式 | 条件 |
| --- | --- | --- | --- | --- |
| Kobo 台湾站 | `聖彼得的送葬隊伍`（`WJDU5pBIGDaSYLdf4zp7mA`） | 繁体中文 | `purchase` | 地区 TW，需账号（`requires_auth=true`），DRM 未确认 |
| HyRead ebook | `聖彼得的送葬隊伍`（`id=337063`） | 繁体中文 | `library_borrow` | 地区 TW，需登录/借阅权限 |

两条记录都只关联到繁体版 Edition（与简体版 ISBN `9787559629524` 区分为不同版本），不会把繁体版商品页标成简体版免费下载。

## 字段映射

| YAML 字段 | OBS 字段 |
| --- | --- |
| `id` | `source_record_id` |
| `title` / `aliases` | 参与匹配的书名与别名（`title` 落库） |
| `authors` / `author_aliases` | 作者与别名（用于匹配/归并） |
| `language` / `publisher` / `isbn13` / `isbn10` | 版本字段 |
| `source_url` | 资源详情页 URL（`Resource.source_url`） |
| `access_points[]` | `access_type` / `url` / `format` / `price` / `currency` / `region` / `requires_auth` / `drm_free` |
| `metadata_license` / `extra_note` | 许可与人工核验说明（写入 `extra`） |

## 已知限制

- 仅覆盖人工登记的条目，不是全站爬取；新平台/新条目需要人工核验后更新 YAML。
- 不提供自动价格/库存/可借状态更新；获取条件以条目登记时页面为准，失效状态由 Availability Checker 或用户反馈更新。
- 平台页面条款可能变化；如平台提供公开 API，应优先开发受支持的连接器替代人工条目。
