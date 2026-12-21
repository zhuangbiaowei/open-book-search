import { type SourcesResponse, apiGet } from "@/lib/api";
import { ACCESS_TYPE_LABELS, SOURCE_KIND_LABELS, formatDate } from "@/lib/format";

const HEALTH_LABELS: Record<string, string> = {
  ok: "正常",
  error: "异常",
  unknown: "未知",
  needs_auth: "需要认证",
  syncing: "同步中",
  disabled: "已停用",
  timeout: "超时",
  quota: "配额受限",
  circuit_open: "熔断中",
};

const HEALTH_STYLES: Record<string, string> = {
  ok: "border-emerald-200 bg-emerald-50 text-emerald-700",
  error: "border-rose-200 bg-rose-50 text-rose-700",
  unknown: "border-stone-200 bg-stone-50 text-stone-500",
  needs_auth: "border-amber-200 bg-amber-50 text-amber-800",
  syncing: "border-sky-200 bg-sky-50 text-sky-800",
  disabled: "border-stone-200 bg-stone-50 text-stone-500",
  timeout: "border-amber-200 bg-amber-50 text-amber-800",
  quota: "border-amber-200 bg-amber-50 text-amber-800",
  circuit_open: "border-rose-200 bg-rose-50 text-rose-700",
};

export default async function SourcesPage() {
  const { data, error } = await apiGet<SourcesResponse>("/api/v1/sources");

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">数据源</h1>
        <p className="mt-2 text-sm text-stone-600">
          每个数据源都声明了支持的语言、检索字段、批量同步能力、访问限制与元数据许可。所有连接器均为可插拔组件。
        </p>
      </header>

      {error && (
        <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-800">
          加载数据源失败：{error.message}
        </div>
      )}

      {data && (
        <div className="space-y-4">
          <p className="text-sm text-stone-500">共 {data.count} 个已注册数据源</p>
          {data.sources.map((source) => (
            <article key={source.id} className="obs-card p-5">
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div>
                  <h2 className="flex items-center gap-2 text-base font-semibold">
                    {source.name}
                    <span className="font-mono text-xs font-normal text-stone-400">{source.id}</span>
                  </h2>
                  <p className="mt-1 text-sm text-stone-600">{source.description}</p>
                </div>
                <div className="flex flex-col items-end gap-1">
                  <span
                    className={`obs-badge ${HEALTH_STYLES[source.health.status] ?? "border-stone-200 bg-stone-50 text-stone-500"}`}
                  >
                    {HEALTH_LABELS[source.health.status] ?? source.health.status}
                  </span>
                  <span className="text-xs text-stone-400">
                    {source.enabled ? "已启用" : "已停用"} · 最近检查 {formatDate(source.health.last_health_at)}
                  </span>
                  {source.sync && (
                    <span className="text-xs text-stone-400">
                      同步状态 {source.sync.status} · 最近同步 {formatDate(source.sync.checkpoint_at)}
                    </span>
                  )}
                </div>
              </div>

              {source.health.last_error && (
                <p className="mt-2 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-900">
                  最近错误：{source.health.last_error}
                </p>
              )}

              <dl className="mt-4 grid grid-cols-1 gap-x-6 gap-y-2 text-xs sm:grid-cols-2 lg:grid-cols-3">
                <div>
                  <dt className="text-stone-400">类型</dt>
                  <dd className="mt-0.5 text-stone-700">{SOURCE_KIND_LABELS[source.kind] ?? source.kind}</dd>
                </div>
                <div>
                  <dt className="text-stone-400">能力</dt>
                  <dd className="mt-0.5 text-stone-700">
                    {[source.supports_live_search ? "实时搜索" : null, source.supports_bulk_sync ? "批量同步" : null]
                      .filter(Boolean)
                      .join(" + ") || "仅元数据"}
                    {source.requires_auth ? " · 需要认证" : ""}
                  </dd>
                </div>
                <div>
                  <dt className="text-stone-400">检索字段</dt>
                  <dd className="mt-0.5 text-stone-700">{source.search_fields.join(", ") || "—"}</dd>
                </div>
                <div>
                  <dt className="text-stone-400">语言</dt>
                  <dd className="mt-0.5 text-stone-700">{source.languages.join(", ")}</dd>
                </div>
                <div>
                  <dt className="text-stone-400">提供获取方式</dt>
                  <dd className="mt-0.5 flex flex-wrap gap-1 text-stone-700">
                    {source.access_types.map((type) => (
                      <span key={type}>{ACCESS_TYPE_LABELS[type] ?? type}</span>
                    ))}
                  </dd>
                </div>
                <div>
                  <dt className="text-stone-400">元数据许可 / 限流</dt>
                  <dd className="mt-0.5 text-stone-700">
                    {source.metadata_license} · {source.rate_limit.requests_per_minute} 次/分钟
                  </dd>
                </div>
              </dl>

              <p className="mt-3 text-xs text-stone-400">
                <a
                  href={source.homepage}
                  target="_blank"
                  rel="noreferrer noopener"
                  className="hover:text-accent"
                >
                  数据源主页 ↗
                </a>
                <span className="ml-3">连接器版本 {source.version}</span>
              </p>
            </article>
          ))}
        </div>
      )}
    </div>
  );
}
