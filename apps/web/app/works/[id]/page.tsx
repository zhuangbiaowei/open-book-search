import Link from "next/link";
import { notFound } from "next/navigation";

import { AccessBadge, StatusBadge } from "@/components/Badges";
import { DiscoveryActions } from "@/components/DiscoveryActions";
import { FeedbackButton } from "@/components/FeedbackButton";
import { ResourceDownloadButton } from "@/components/ResourceDownloadButton";
import { type AccessPointFull, type WorkDetail, apiGet } from "@/lib/api";
import { SOURCE_KIND_LABELS, accessLabel, formatDate } from "@/lib/format";

const ACCESS_ORDER = [
  "free_download",
  "free_online_read",
  "library_borrow",
  "institutional_subscription",
  "purchase",
  "metadata_only",
  "unknown_entitlement",
];

function conditionLabels(point: AccessPointFull): string[] {
  const labels: string[] = [];
  if (point.requires_auth) labels.push("需要登录/权限");
  if (point.price !== null && point.price !== undefined) {
    labels.push(`${point.currency ?? ""} ${point.price}`.trim());
  }
  if (point.region) labels.push(`地区：${point.region}`);
  if (point.drm_free === true) labels.push("无 DRM");
  else if (point.drm_free === false) labels.push("受 DRM 限制");
  else labels.push("DRM 未确认");
  return labels;
}

export default async function WorkPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const { data, error } = await apiGet<WorkDetail>(`/api/v1/works/${encodeURIComponent(id)}`);

  if (error?.code === "OBS-WORK-404" || !data) {
    if (error?.code === "OBS-WORK-404") notFound();
    return (
      <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-800">
        加载详情失败：{error?.message ?? "未知错误"}
      </div>
    );
  }

  const work = data;
  const allPoints = work.editions.flatMap((edition) =>
    edition.resources.flatMap((resource) =>
      resource.access_points.map((point) => ({ point, resource, edition })),
    ),
  );
  const usablePoints = allPoints.filter(
    ({ point }) => point.access_type !== "metadata_only" && point.status !== "broken",
  );
  const downloadOptions = work.editions.flatMap((edition) =>
    edition.resources.flatMap((resource) =>
      resource.download
        ? [
            {
              resource_id: resource.download.resource_id,
              edition_title: resource.download.edition_title ?? edition.title,
              edition_language: resource.download.edition_language ?? edition.language,
              format: resource.download.format ?? resource.format,
              available: Boolean(resource.download.available),
              unavailable_reason: resource.download.unavailable_reason,
            },
          ]
        : [],
    ),
  );

  return (
    <article className="space-y-8">
      <nav className="text-xs text-stone-500">
        <Link href="/" className="hover:text-accent">
          首页
        </Link>
        <span className="mx-1">/</span>
        <Link href={`/search?q=${encodeURIComponent(work.title)}`} className="hover:text-accent">
          搜索“{work.title}”
        </Link>
        <span className="mx-1">/</span>
        <span>著作详情</span>
      </nav>

      <header className="flex flex-col gap-6 sm:flex-row">
        {work.cover_url ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img
            src={work.cover_url}
            alt={`${work.title} 封面`}
            className="h-56 w-40 shrink-0 rounded-lg border border-stone-200 object-cover shadow-sm"
          />
        ) : (
          <div className="flex h-56 w-40 shrink-0 items-center justify-center rounded-lg border border-stone-200 bg-stone-50 text-sm text-stone-400">
            无封面
          </div>
        )}
        <div className="min-w-0 flex-1 space-y-3">
          <div>
            <h1 className="text-2xl font-semibold leading-tight tracking-tight">{work.title}</h1>
            {work.original_title && (
              <p className="mt-1 text-sm text-stone-500">原名：{work.original_title}</p>
            )}
          </div>
          <p className="text-sm text-stone-700">
            {work.authors.length > 0 ? work.authors.join(" / ") : "作者未知"}
            {work.first_published_year ? ` · 首次出版 ${work.first_published_year}` : ""}
          </p>
          <div className="flex flex-wrap items-center gap-1.5">
            {Object.entries(work.access_summary).map(([type, count]) => (
              <AccessBadge key={type} type={type} count={count} />
            ))}
            {work.languages.map((language) => (
              <span key={language} className="obs-badge border-stone-200 bg-white text-stone-600">
                {language}
              </span>
            ))}
          </div>
          {work.description && (
            <p className="whitespace-pre-line text-sm leading-relaxed text-stone-600">
              {work.description}
            </p>
          )}
          {work.subjects.length > 0 && (
            <p className="text-xs text-stone-500">主题：{work.subjects.slice(0, 8).join(" · ")}</p>
          )}
          {work.identifiers.length > 0 && (
            <p className="font-mono text-xs text-stone-400">{work.identifiers.join("  ")}</p>
          )}
        </div>
      </header>

      <section className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-lg font-semibold">获取这本书</h2>
          <div className="flex flex-wrap items-center gap-2">
            <ResourceDownloadButton options={downloadOptions} />
            <DiscoveryActions workId={work.work_id} hasEntries={allPoints.length > 0} />
          </div>
        </div>

        <h3 className="text-base font-semibold">
          版本与获取入口
          <span className="ml-2 text-sm font-normal text-stone-500">共 {work.editions.length} 个版本</span>
        </h3>

        {usablePoints.length === 0 && (
          <div className="rounded-xl border border-stone-200 bg-stone-50 p-4 text-sm text-stone-600">
            <p className="font-medium text-stone-800">暂未找到可用获取入口</p>
            <p className="mt-1 text-xs text-stone-500">
              这不代表这本书没有电子版；当前仅保留书目信息，可点击“查找可用获取渠道”或稍后重试。
            </p>
          </div>
        )}

        {work.editions.map((edition) => (
          <div key={edition.edition_id} className="obs-card overflow-hidden">
            <div className="flex flex-wrap items-start justify-between gap-3 border-b border-stone-100 bg-stone-50/60 px-5 py-3">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <h4 className="text-sm font-medium">{edition.title}</h4>
                  {edition.variant_note && (
                    <span className="obs-badge border-amber-200 bg-amber-50 text-amber-800">
                      {edition.variant_note}
                    </span>
                  )}
                </div>
                <p className="mt-0.5 text-xs text-stone-500">
                  {[
                    edition.publisher,
                    edition.published_year ? String(edition.published_year) : null,
                    edition.language,
                    edition.isbn13 ? `ISBN ${edition.isbn13}` : null,
                    edition.isbn10 && !edition.isbn13 ? `ISBN ${edition.isbn10}` : null,
                  ]
                    .filter(Boolean)
                    .join(" · ") || "版本信息有限"}
                </p>
                {edition.translators.length > 0 && (
                  <p className="mt-0.5 text-xs text-stone-500">译者：{edition.translators.join(" / ")}</p>
                )}
              </div>
            </div>

            <div className="divide-y divide-stone-100">
              {edition.resources.map((resource) => {
                const grouped = new Map<string, AccessPointFull[]>();
                for (const point of resource.access_points) {
                  const bucket = grouped.get(point.access_type) ?? [];
                  bucket.push(point);
                  grouped.set(point.access_type, bucket);
                }
                const orderedTypes = [
                  ...ACCESS_ORDER.filter((type) => grouped.has(type)),
                  ...[...grouped.keys()].filter((type) => !ACCESS_ORDER.includes(type)),
                ];
                return (
                  <div
                    key={resource.resource_id}
                    className="space-y-3 px-5 py-4"
                    data-testid="work-resource"
                    data-resource-id={resource.resource_id}
                    data-resource-format={resource.format}
                    data-download-available={
                      resource.download ? String(Boolean(resource.download.available)) : "false"
                    }
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-stone-500">
                      <span>
                        来源：<span className="font-medium text-stone-700">{resource.source_name}</span>
                        {resource.format !== "unknown" ? ` · ${resource.format.toUpperCase()}` : ""}
                        {resource.language ? ` · ${resource.language}` : ""}
                        {resource.metadata_license ? ` · 元数据许可：${resource.metadata_license}` : ""}
                      </span>
                      {resource.source_url && (
                        <a
                          href={resource.source_url}
                          target="_blank"
                          rel="noreferrer noopener"
                          className="hover:text-accent"
                        >
                          查看资源详情页 ↗
                        </a>
                      )}
                    </div>

                    {orderedTypes.length === 0 && (
                      <p className="text-xs text-stone-400">该来源暂无已验证获取入口</p>
                    )}

                    {orderedTypes.map((type) => (
                      <div key={type} className="space-y-2">
                        <div className="flex items-center gap-2">
                          <AccessBadge type={type} />
                          <span className="text-xs text-stone-500">
                            {grouped.get(type)?.length ?? 0} 个入口
                          </span>
                        </div>
                        <ul className="space-y-2">
                          {(grouped.get(type) ?? []).map((point) => (
                            <li
                              key={point.id}
                              className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-stone-200 px-3 py-2"
                            >
                              <a
                                href={point.url}
                                target="_blank"
                                rel="noreferrer noopener"
                                className="text-sm font-medium text-accent underline decoration-dotted underline-offset-2 hover:text-teal-800"
                              >
                                前往获取 · {accessLabel(point.access_type)} ↗
                              </a>
                              <span className="text-xs text-stone-500">
                                {resource.source_name}
                                {point.format !== "unknown" ? ` · ${point.format.toUpperCase()}` : ""}
                                {resource.language ? ` · ${resource.language}` : ""}
                              </span>
                              {conditionLabels(point).map((label) => (
                                <span
                                  key={label}
                                  className="obs-badge border-stone-200 bg-white text-stone-600"
                                >
                                  {label}
                                </span>
                              ))}
                              <StatusBadge status={point.status} />
                              <span className="text-xs text-stone-400">
                                最近验证：{formatDate(point.last_checked_at)}
                                {point.http_status ? ` · HTTP ${point.http_status}` : ""}
                              </span>
                              <span className="ml-auto">
                                <FeedbackButton targetUrl={point.url} workId={work.work_id} />
                              </span>
                            </li>
                          ))}
                        </ul>
                      </div>
                    ))}
                  </div>
                );
              })}
            </div>
          </div>
        ))}
      </section>

      <section className="space-y-2">
        <h2 className="text-lg font-semibold">元数据来源</h2>
        <ul className="grid gap-2 sm:grid-cols-2">
          {work.metadata_sources.map((source) => (
            <li key={source.source_id} className="obs-card px-4 py-3 text-xs text-stone-600">
              <p className="text-sm font-medium text-ink">{source.name}</p>
              <p className="mt-1">
                {SOURCE_KIND_LABELS[source.kind] ?? source.kind}
                {source.metadata_license ? ` · 元数据许可：${source.metadata_license}` : ""}
              </p>
              {source.source_url && (
                <a
                  href={source.source_url}
                  target="_blank"
                  rel="noreferrer noopener"
                  className="mt-1 inline-block text-accent hover:underline"
                >
                  查看原始记录 ↗
                </a>
              )}
            </li>
          ))}
        </ul>
        <p className="pt-2 text-xs text-stone-400">
          元数据可能来自多个数据源，获取入口的权利状态与可用性以最近验证时间为准；标记“权利状态尚未确认”的入口不代表可自由使用。
        </p>
      </section>
    </article>
  );
}
