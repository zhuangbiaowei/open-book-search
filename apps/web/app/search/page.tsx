import Link from "next/link";

import { AccessBadge, StatusBadge } from "@/components/Badges";
import { ResourceDownloadButton } from "@/components/ResourceDownloadButton";
import { SearchForm } from "@/components/SearchForm";
import { type ApiError, type SearchResponse, apiGet } from "@/lib/api";
import { formatDate } from "@/lib/format";

type SP = Record<string, string | string[] | undefined>;

const KEYS = [
  "q",
  "title",
  "author",
  "isbn",
  "doi",
  "publisher",
  "year_from",
  "year_to",
  "lang",
  "access_type",
  "format",
  "sort",
  "downloadable",
  "page",
  "page_size",
] as const;

const QUERY_KEYS = ["q", "title", "author", "isbn", "doi", "publisher"];

function pick(sp: SP, key: string): string {
  const value = sp[key];
  return (Array.isArray(value) ? value[0] : value) ?? "";
}

function buildHref(sp: SP, overrides: Record<string, string | null> = {}): string {
  const params = new URLSearchParams();
  for (const key of KEYS) {
    const value = key in overrides ? overrides[key] : pick(sp, key);
    if (value) params.set(key, value);
  }
  const qs = params.toString();
  return qs ? `/search?${qs}` : "/search";
}

export default async function SearchPage({
  searchParams,
}: {
  searchParams: Promise<SP>;
}) {
  const sp = await searchParams;
  const values: Record<string, string> = {};
  for (const key of KEYS) values[key] = pick(sp, key);

  const hasQuery = QUERY_KEYS.some((key) => values[key]);
  let data: SearchResponse | null = null;
  let error: ApiError | null = null;

  if (hasQuery) {
    const params = new URLSearchParams();
    for (const key of KEYS) {
      if (values[key]) params.set(key, values[key]);
    }
    const result = await apiGet<SearchResponse>(`/api/v1/search?${params.toString()}`);
    data = result.data;
    error = result.error;
  }

  const page = Number(values.page || "1") || 1;

  return (
    <div className="space-y-6">
      <SearchForm values={values} />

      {!hasQuery && (
        <p className="text-sm text-stone-500">输入书名、作者、ISBN 或一句话描述开始检索。</p>
      )}

      {error && (
        <div className="rounded-xl border border-rose-200 bg-rose-50 p-4 text-sm text-rose-800">
          <p className="font-medium">检索失败：{error.message}</p>
          <p className="mt-1 text-xs text-rose-600">错误码 {error.code}</p>
        </div>
      )}

      {data && (
        <>
          <div className="flex flex-wrap items-center justify-between gap-3 text-sm text-stone-600">
            <div>
              找到 <span className="font-semibold text-ink">{data.results.length}</span> 条主要结果
              {data.has_more ? "（还有更多）" : ""}
              <span className="ml-3 text-xs text-stone-400">
                耗时 {data.timings_ms.total ?? 0}ms · 排序配置 {data.rank_config_version}
              </span>
            </div>
            {data.cache === "hit" && <span className="text-xs text-stone-400">缓存命中</span>}
          </div>

          {data.partial && (
            <div className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
              部分数据源本次响应超时或出错（{data.failed_sources.join("、")}），当前结果可能不完整，可稍后重试。
            </div>
          )}

          {!data.partial && (data.skipped_sources?.length ?? 0) > 0 && (
            <p className="text-xs text-stone-500">
              已自动跳过暂时限流或配额受限的数据源（{data.skipped_sources?.join("、")}），不影响其它来源的结果；
              <Link href="/sources" className="text-accent underline decoration-dotted">
                查看数据源状态
              </Link>
            </p>
          )}

          {data.results.length === 0 && (
            <div className="obs-card p-8 text-center text-sm text-stone-600">
              <p className="font-medium text-ink">没有找到匹配的图书</p>
              <p className="mt-2">
                可以尝试：更换关键词、去掉筛选条件、使用 ISBN 精确检索，或稍后重试（部分数据源可能暂时不可用）。
              </p>
            </div>
          )}

          <ul className="space-y-4">
            {data.results.map((item) => (
              <li key={item.work_id} className="obs-card p-5">
                <div className="flex gap-4">
                  {item.cover_url ? (
                    // eslint-disable-next-line @next/next/no-img-element
                    <img
                      src={item.cover_url}
                      alt={`${item.title} 封面`}
                      className="hidden h-32 w-22 shrink-0 rounded-md border border-stone-200 object-cover sm:block"
                      loading="lazy"
                    />
                  ) : (
                    <div className="hidden h-32 w-22 shrink-0 items-center justify-center rounded-md border border-stone-200 bg-stone-50 text-xs text-stone-400 sm:flex">
                      无封面
                    </div>
                  )}

                  <div className="min-w-0 flex-1 space-y-2">
                    <div>
                      <Link
                        href={`/works/${item.work_id}`}
                        className="text-lg font-medium leading-snug text-ink hover:text-accent"
                      >
                        {item.title}
                      </Link>
                      {item.original_title && (
                        <p className="text-xs text-stone-500">原名：{item.original_title}</p>
                      )}
                      <p className="mt-1 text-sm text-stone-600">
                        {item.authors.length > 0 ? item.authors.join(" / ") : "作者未知"}
                        {item.year ? ` · ${item.year}` : ""}
                        {item.languages.length > 0 ? ` · ${item.languages.join(", ")}` : ""}
                      </p>
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5">
                      {Object.entries(item.access_summary).map(([type, count]) => (
                        <AccessBadge key={type} type={type} count={count} />
                      ))}
                      {item.available_formats.length > 0 && (
                        <span className="ml-1 text-xs text-stone-500">
                          格式：{item.available_formats.join(" / ")}
                        </span>
                      )}
                    </div>

                    <div className="flex flex-wrap items-center gap-3 pt-1">
                      {item.primary_access && (
                        <>
                          <a
                            href={item.primary_access.url}
                            target="_blank"
                            rel="noreferrer noopener"
                            className="obs-btn px-3 py-1.5 text-xs"
                          >
                            {item.primary_access.access_type_label} · {item.primary_access.source_id}
                            {item.primary_access.edition_language
                              ? ` · ${item.primary_access.edition_language}`
                              : ""}{" "}
                            ↗
                          </a>
                          <StatusBadge status={item.primary_access.status} />
                          <span className="text-xs text-stone-400">
                            验证时间：{formatDate(item.primary_access.last_checked_at)}
                          </span>
                        </>
                      )}
                      {!item.primary_access && (
                        <span className="text-xs text-stone-500">暂未找到可用获取入口</span>
                      )}
                      <ResourceDownloadButton options={item.downloads ?? []} />
                      <Link
                        href={`/works/${item.work_id}`}
                        className="text-xs text-accent underline decoration-dotted"
                      >
                        查看全部版本与入口（{item.access_points.length}）
                      </Link>
                    </div>
                  </div>
                </div>
              </li>
            ))}
          </ul>

          {(page > 1 || data.has_more) && (
            <nav className="flex items-center justify-between pt-2 text-sm">
              {page > 1 ? (
                <Link className="obs-btn-ghost" href={buildHref(sp, { page: String(page - 1) })}>
                  ← 上一页
                </Link>
              ) : (
                <span />
              )}
              <span className="text-xs text-stone-500">第 {page} 页</span>
              {data.has_more ? (
                <Link className="obs-btn-ghost" href={buildHref(sp, { page: String(page + 1) })}>
                  下一页 →
                </Link>
              ) : (
                <span />
              )}
            </nav>
          )}
        </>
      )}
    </div>
  );
}
