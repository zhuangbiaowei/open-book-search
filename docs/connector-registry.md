# Connector Registry 规格（M7）

> 对应《开发计划.md》M7、`docs/connector-guide.md`、`registry/index.json`。

## 1. 目的

Connector Registry 是连接器的**可发现索引**：告诉社区有哪些连接器、维护者是谁、版本与许可、是否通过审核、从哪里安装。
它是"审核清单 + 版本固定 + 来源声明"的最小实现，不运行任何中心服务：一个 JSON 文件放在仓库里即可被
`obs connector registry` 与未来的 Web 页面读取（也可由机构/社区 fork 自己的 registry）。

## 2. 文件位置与结构

- 路径：仓库根 `registry/index.json`（可用 `--registry` 指定其他文件）。
- 顶层：

```json
{
  "schema_version": 1,
  "updated_at": "2026-12-21",
  "connectors": [ { ...entry... } ]
}
```

- 条目字段：

| 字段 | 必填 | 说明 |
| --- | --- | --- |
| `id` | ✅ | 连接器唯一标识（小写字母/数字/下划线，2—49 位，字母开头），必须与 `manifest.id` 一致 |
| `name` | ✅ | 显示名称 |
| `version` | ✅ | 连接器版本，须与已安装 manifest 一致 |
| `kind` | ✅ | 数据源类型（`SourceKind` 值），须与 manifest 一致 |
| `description` | ✅ | 一句话说明 |
| `origin` | ✅ | `builtin` / `pypi` / `git` / `local` |
| `package` | builtin 必填 | 发行包名（内置连接器为 `obs-adapters`） |
| `repository` | `origin=git` 必填 | 源码仓库 URL |
| `license` | ✅ | 代码许可（Apache-2.0 等） |
| `metadata_license` | ✅ | 元数据许可，须与 manifest 一致 |
| `access_types` | 建议 | 声明的获取方式列表；若填写须与 manifest 完全一致 |
| `checksum` | `pypi`/`git` 必填 | `sha256:<64位十六进制>`（构建产物或源码包校验和） |
| `contributor` / `maintainers` | 建议 | 贡献者与维护者 |
| `review` | ✅ | `{ "status": "approved\|pending\|rejected", "reviewed_at": "YYYY-MM-DD", "notes": "..." }`；`approved` 必须有 `reviewed_at` |

## 3. 审核流程与清单

`review.status` 变更须在 PR 中完成，审核记录随条目更新。审核清单（每项都要有证据）：

1. **数据源核查记录**：已新增 `docs/sources/<id>.md`（许可、访问条款、限流、字段映射、访问类型依据）；
2. **访问类型不推断**：`manifest.access_types` ⊆ 枚举，且每个 `access_type` 都能由源字段显式映射；
3. **能力声明一致**：`supports_live_search`/`supports_bulk_sync` 与实现一致（`validate_adapter` 通过）；
4. **出站域名最小化**：`manifest.domains` 仅包含必要主机名，不含协议/路径/通配符；
5. **不绕过限制**：无认证绕过、DRM 处理、付费墙穿透、超限抓取；限流与超时按 manifest 声明；
6. **契约测试**：`tests/adapters/` 或连接器自带 `tests/` 含离线回放用例并覆盖访问类型映射；
7. **许可与来源**：`license` / `metadata_license` 真实；非内置来源提供 `checksum` 与 `repository`。

审核状态语义：

| 状态 | 含义 |
| --- | --- |
| `approved` | 通过上述清单，可被推荐安装；内置连接器均为 `approved` |
| `pending` | 已提交待审核（可展示，不推荐安装） |
| `rejected` | 未通过（保留记录与原因） |

## 4. 命令

```bash
# 校验 registry（schema、必填字段、重复 id、checksum 格式，并与已安装 manifest 核对版本/类型/许可/访问类型）
uv run obs connector registry verify

# 列出 registry 条目
uv run obs connector registry list

# 查看当前可发现的连接器（内置 + 通过 entry point 安装的第三方）
uv run obs connector list

# 本地连接器工程（含 pyproject.toml 与 entry point）安装 / 卸载
uv run obs connector install connectors/my_source
uv run obs connector uninstall my_source
```

安装机制：`obs connector install <path>` 执行 `uv pip install -e <path>`（无 uv 时回退 `pip install -e`），
安装后连接器通过 `[project.entry-points."obs.adapters"]` 被发现。`obs connector uninstall <id>` 依据 entry point
所属发行包名卸载。安装后重启 API，或调用 `POST /api/v1/admin/reload`（文件监视也会自动触发）即可生效。

## 5. 校验规则（`obs_sdk.registry.verify_registry`）

- schema：`schema_version == 1`，`connectors` 为数组；
- 条目：必填字段、`id` 格式与唯一性、`origin` / `review.status` 合法性、`approved` 必须有 `reviewed_at`、
  `pypi`/`git` 必须有合法 `checksum`、`git` 必须有 `repository`；
- 与已安装 manifest 对齐（若该 id 已安装）：`version`、`kind`、`metadata_license` 一致；若条目声明 `access_types`，
  须与 manifest 的 `access_types` 集合一致。

校验失败时 `obs connector registry verify` 退出码为 1，并在 `issues[]` 中给出 `{id, issue}`。

## 6. 当前 Registry 状态

`registry/index.json` 收录 **12 个内置连接器**（`gutenberg`、`openlibrary`、`standardebooks`、`internetarchive`、
`googlebooks`、`doab`、`oapen`、`shuge`、`swarmholler`、`manycopies`、`sybil_library`、`verified_links`），全部 `review.status=approved`，与 `packages/adapters` 的实现及
`docs/sources/*.md` 核查记录一一对应。第三方连接器通过 `obs connector new` 模板生成后，按第 3 节清单提交 PR
并新增 registry 条目即可进入 Registry。
