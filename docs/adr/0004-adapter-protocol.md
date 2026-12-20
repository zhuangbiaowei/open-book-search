# ADR-0004 连接器协议与横切能力

- 状态：采纳
- 日期：M1

## 决策

1. 连接器为独立 Python 包（`packages/adapters/obs_adapters/<source_id>.py`），继承 `BaseAdapter`，定义 `ADAPTER` 类与类属性 `manifest: AdapterManifest`。
2. `BaseAdapter` 统一实现：域名白名单守卫（`manifest.domains`，防 SSRF）、超时（单请求 `timeout_ms`）、幂等 GET 重试 1 次（指数退避 + 抖动）、令牌桶限流、熔断（连续失败阈值 → 打开 → 半开试探）、舱壁（每源信号量）、统一 User-Agent、可用性探测（HEAD 优先，403/405/501 回退流式 GET 仅读首块，不下载内容）。
3. 连接器只返回 `AdapterRecord` DTO（含 `access_points[]`、`metadata_license`、`source_url`），不接触数据库与领域实体；映射与归并入库由 `IngestService` 完成。
4. 注册：内置 8 个连接器显式列出；第三方连接器通过 entry point 组 `obs.adapters` 发现（`load_entry_point_adapters`）。`manifest.id` 必须唯一，声明 `supports_live_search` 时必须声明 `search_fields`。
5. 可配置启停：`config/sources.yaml` 的 `enabled`、`rate_limit_rpm`、`timeout_ms`、`options` 以及 `*_env` 凭据环境变量；`/api/v1/sources` 暴露 manifest 与健康状态。
6. 共享实现：OAI-PMH 数据源共用 `OAIAdapter` 基类；OpenAI 式分页/游标在 `SyncBatch` 中统一表达（`records / next_cursor / done`）。
7. 审计约束：连接器不得绕过认证/DRM/限流；可用类型只能取 `manifest.access_types` 声明的枚举。

## 后果

- 每个连接器可用 `respx` 录制 JSON/XML 夹具做离线契约测试（见 `tests/adapters/`）。
- Redis 可用时由 API 层注入 `RedisRateLimiter` / `RedisCircuitBreaker` 实现跨实例共享，协议不变。
