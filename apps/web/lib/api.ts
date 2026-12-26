export function apiBase(): string {
  return (process.env.OBS_API_INTERNAL_URL || "http://localhost:8000").replace(/\/$/, "");
}

export type ApiError = { code: string; message: string; trace_id?: string };

export async function apiGet<T>(path: string): Promise<{ data: T | null; error: ApiError | null }> {
  try {
    const response = await fetch(`${apiBase()}${path}`, {
      cache: "no-store",
      headers: { Accept: "application/json" },
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) {
      return {
        data: null,
        error: payload?.error ?? { code: `HTTP-${response.status}`, message: "请求失败" },
      };
    }
    return { data: payload as T, error: null };
  } catch {
    return {
      data: null,
      error: { code: "OBS-WEB-001", message: "无法连接检索服务，请确认 API 已启动" },
    };
  }
}

// ---- 响应类型（与 apps/api/obs_api/schemas.py 对齐） ----

export interface AccessPointBrief {
  id: string | null;
  access_type: string;
  access_type_label: string;
  source_id: string;
  url: string;
  format: string;
  status: string;
  price: number | null;
  currency: string | null;
  requires_auth: boolean;
  last_checked_at: string | null;
  edition_id?: string | null;
  edition_title?: string | null;
  edition_language?: string | null;
}

export interface AccessPointFull extends AccessPointBrief {
  region: string | null;
  drm_free: boolean | null;
  http_status: number | null;
  latency_ms: number | null;
}

export interface DownloadOption {
  resource_id: string;
  edition_id: string;
  edition_title: string;
  edition_language: string | null;
  format: string;
  source_id: string;
  provider: string;
  available: boolean;
  unavailable_reason?: string | null;
}

export interface SearchResultItem {
  work_id: string;
  title: string;
  original_title: string | null;
  authors: string[];
  languages: string[];
  subjects: string[];
  year: number | null;
  cover_url: string | null;
  provisional: boolean;
  matched_edition_id: string | null;
  access_summary: Record<string, number>;
  available_formats: string[];
  primary_access: AccessPointBrief | null;
  access_points: AccessPointBrief[];
  downloads: DownloadOption[];
  source_ids: string[];
}

export interface SearchResponse {
  results: SearchResultItem[];
  page: { page: number; page_size: number };
  total: number | null;
  has_more: boolean;
  partial: boolean;
  failed_sources: string[];
  skipped_sources?: string[];
  timings_ms: Record<string, number>;
  rank_config_version: string;
  cache: string;
  queried_sources?: string[];
  discovery_scheduled?: number | null;
}

export interface ResourceOut {
  resource_id: string;
  source_id: string;
  source_record_id?: string | null;
  source_name: string;
  format: string;
  language: string | null;
  metadata_license: string | null;
  source_url: string | null;
  access_points: AccessPointFull[];
  download?: DownloadOption | null;
}

export interface EditionOut {
  edition_id: string;
  work_id: string | null;
  title: string;
  subtitle: string | null;
  language: string | null;
  publisher: string | null;
  published_year: number | null;
  isbn10: string | null;
  isbn13: string | null;
  translators: string[];
  pages: number | null;
  edition_statement: string | null;
  cover_url: string | null;
  toc: string[];
  subjects: string[];
  variant_note?: string | null;
  resources: ResourceOut[];
}

export interface WorkDetail {
  work_id: string;
  title: string;
  original_title: string | null;
  authors: string[];
  languages: string[];
  subjects: string[];
  description: string | null;
  first_published_year: number | null;
  provisional: boolean;
  identifiers: string[];
  cover_url: string | null;
  access_summary: Record<string, number>;
  metadata_sources: Array<{
    source_id: string;
    name: string;
    kind: string;
    metadata_license: string | null;
    source_url: string | null;
  }>;
  editions: EditionOut[];
  redirected_from?: string | null;
}

export interface SourceOut {
  id: string;
  name: string;
  kind: string;
  description: string;
  homepage: string;
  languages: string[];
  book_types: string[];
  search_fields: string[];
  supports_bulk_sync: boolean;
  supports_live_search: boolean;
  requires_auth: boolean;
  rate_limit: { requests_per_minute: number; burst: number };
  metadata_license: string;
  access_types: string[];
  version: string;
  enabled: boolean;
  health: { status: string; last_health_at: string | null; last_error: string | null };
  sync: {
    status: string;
    cursor: string | null;
    checkpoint_at: string | null;
    last_error: string | null;
  } | null;
}

export interface SourcesResponse {
  sources: SourceOut[];
  count: number;
}
